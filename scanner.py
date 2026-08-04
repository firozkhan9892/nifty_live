import os, sys, logging, json
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
from datetime import datetime, timezone, timedelta
import pandas as pd
import yfinance as yf
import numpy as np

from config import Config
from features import compute_features, features_to_array, compute_atr
from signals import compute_indicator_signals, compute_bias_score, combine_with_regime_and_tf, hybrid_ml_first
from model import HybridModel, load_model
from deep_model import load_lstm
from options_data import compute_options_bias
from regime import detect_regime, regime_to_strategy
from multitf import get_multi_tf_alignment

logging.basicConfig(level=logging.ERROR)
IST = timezone(timedelta(hours=5, minutes=30))

SYMBOLS = {
    "Nifty": "^NSEI",
    "BankNifty": "^NSEBANK",
    "FinNifty": "NIFTY_FIN_SERVICE.NS",
}

REGIME_RISK = {
    "trending_up": "low",
    "trending_down": "low",
    "sideways": "medium",
    "volatile": "high",
}

REGIME_SCORE_BONUS = {
    "trending_up": 15,
    "trending_down": 12,
    "sideways": 5,
    "volatile": -10,
}

TF_BONUS_MAP = {
    "bullish": 10,
    "bearish": 10,
    "neutral": 0,
    "mixed": -5,
}

def score_opportunity(data):
    if data.get("error") or data.get("signal") in ("N/A", "ERR"):
        return 0
    conf = data.get("confidence", 0)
    rr = data.get("rr", 0)
    regime = data.get("regime", "unknown")
    tf = data.get("tf_alignment", "neutral")
    regime_bonus = REGIME_SCORE_BONUS.get(regime, 0)
    tf_bonus = TF_BONUS_MAP.get(tf, 0)
    risk_penalty = -10 if REGIME_RISK.get(regime, "medium") == "high" else 0
    signal_bonus = 5 if data.get("signal") in ("BUY", "SELL") else 0
    rr_bonus = min(15, rr * 5)
    score = conf * 0.5 + regime_bonus + tf_bonus + risk_penalty + signal_bonus + rr_bonus
    return round(max(0, score), 1)

def rank_assets(results):
    ranked = []
    for name, data in results.items():
        if data.get("error"):
            continue
        s = score_opportunity(data)
        risk = REGIME_RISK.get(data.get("regime", ""), "medium")
        ranked.append({"rank": 0, "name": name, "score": s, "risk": risk, **data})
    ranked.sort(key=lambda x: x["score"], reverse=True)
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
    return ranked

class AssetScanner:
    def __init__(self):
        self.config = Config()
        self.xgb = None
        self.lstm = None
        self.hybrid = None
        self._load_models()

    def _load_models(self):
        self.xgb = load_model(self.config.MODEL_PATH)
        lstm_paths = [self.config.LSTM_MODEL_PATH]
        if hasattr(self.config, 'LSTM_WEIGHTS_PATH'):
            lstm_paths.append(self.config.LSTM_WEIGHTS_PATH)
        for p in lstm_paths:
            if p and os.path.exists(p):
                self.lstm = load_lstm(p)
                break
        if self.xgb:
            from model import HybridModel
            self.hybrid = HybridModel(xgb_model=self.xgb, lstm_model=self.lstm, xgb_weight=self.config.XGB_WEIGHT)

    def fetch_data(self, symbol, period="5d", interval="15m"):
        try:
            df = yf.download(symbol, period=period, interval=interval, progress=False)
            if df.empty:
                df = yf.download(symbol, period="15d", interval="15m", progress=False)
            if df.empty:
                return None
            df.columns = ["_".join(c).strip() if isinstance(c, tuple) else c for c in df.columns]
            df = df.reset_index()
            rename_map = {}
            for c in df.columns:
                cl = c.lower().replace(" ", "_")
                if "timestamp" in cl or "datetime" in cl or "date" in cl:
                    rename_map[c] = "timestamp"
                elif "open" in cl and "high" not in cl and "low" not in cl:
                    rename_map[c] = "open"
                elif "high" in cl and "low" not in cl:
                    rename_map[c] = "high"
                elif "low" in cl:
                    rename_map[c] = "low"
                elif "close" in cl and "volume" not in cl:
                    rename_map[c] = "close"
                elif "volume" in cl:
                    rename_map[c] = "volume"
            df = df.rename(columns=rename_map)
            df = df.dropna(subset=["open", "high", "low", "close", "volume"]).reset_index(drop=True)
            return df
        except Exception as e:
            logging.error(f"Fetch error {symbol}: {e}")
            return None

    def scan(self):
        results = {}
        for name, symbol in SYMBOLS.items():
            try:
                df = self.fetch_data(symbol)
                if df is None or len(df) < 55:
                    results[name] = {"error": "Insufficient data", "signal": "N/A", "confidence": 0}
                    continue
                feat = compute_features(df)
                arr = features_to_array(feat)
                if self.hybrid:
                    ml_dir, ml_conf = self.hybrid.predict(df, arr)
                else:
                    ml_dir, ml_conf = True, 50.0
                ind = compute_indicator_signals(df)
                bias = compute_bias_score(ind)
                ltp = round(float(df["close"].iloc[-1]), 2)
                options_score = compute_options_bias(ltp)
                regime_info, dir_score, regime_details = detect_regime(df)
                tf_info = get_multi_tf_alignment()
                strategy = regime_to_strategy(regime_info, dir_score)
                final_dir, final_conf, source = hybrid_ml_first(ml_dir, ml_conf, bias, options_score, regime_details, tf_info)
                if final_dir == 2:
                    final_dir = ml_dir
                    final_conf = ml_conf
                signal = "BUY" if final_dir else "SELL"
                atr_val = float(compute_atr(df).iloc[-1]) if len(df) >= 14 else ltp * 0.005
                sl = ltp - atr_val * 2.0 if final_dir else ltp + atr_val * 2.0
                target = ltp + atr_val * 4.0 if final_dir else ltp - atr_val * 4.0
                rr = abs((target - ltp) / (ltp - sl)) if abs(ltp - sl) > 0 else 0
                risk = REGIME_RISK.get(regime_info, "medium")
                results[name] = {
                    "signal": signal,
                    "confidence": round(final_conf, 1),
                    "ltp": ltp,
                    "sl": round(sl, 2),
                    "target": round(target, 2),
                    "rr": round(rr, 2),
                    "regime": regime_info,
                    "risk": risk,
                    "tf_alignment": tf_info.get("alignment", "N/A") if tf_info else "N/A",
                    "strategy": strategy,
                    "ml_conf": round(ml_conf, 1),
                    "bias": round(bias, 3),
                    "options_score": round(options_score, 3),
                    "error": None,
                }
            except Exception as e:
                results[name] = {"error": str(e), "signal": "ERR", "confidence": 0}
        return results

    def scan_with_ranking(self):
        results = self.scan()
        ranked = rank_assets(results)
        return {"results": results, "ranking": ranked}

    def compare_history(self, days=7):
        from journal import _load as jl
        data = jl()
        trades = data.get("trades", [])
        cutoff = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d")
        recent = [t for t in trades if t.get("date", "") >= cutoff]
        assets = set()
        for t in recent:
            sym = t.get("symbol", "NIFTY")
            assets.add(sym)
        comparison = {}
        for asset in sorted(assets):
            asset_trades = [t for t in recent if t.get("symbol", "NIFTY") == asset]
            executed = [t for t in asset_trades if t.get("status") in ("correct", "wrong")]
            if not executed:
                comparison[asset] = {"signals": len(asset_trades), "executed": 0, "avg_conf": 0, "win_rate": 0, "pnl": 0}
                continue
            wins = sum(1 for t in executed if t["status"] == "correct")
            avg_conf = sum(t.get("confidence", 0) or 0 for t in executed) / len(executed)
            pnl = sum(t.get("pnl_pct", 0) or 0 for t in executed)
            regimes = set()
            for t in executed:
                if t.get("regime"):
                    regimes.add(t["regime"])
            comparison[asset] = {
                "signals": len(asset_trades),
                "executed": len(executed),
                "wins": wins,
                "losses": len(executed) - wins,
                "avg_conf": round(avg_conf, 1),
                "avg_conf_win": round(sum(t.get("confidence", 0) or 0 for t in executed if t["status"] == "correct") / wins, 1) if wins else 0,
                "win_rate": round(wins / len(executed) * 100, 1) if executed else 0,
                "pnl": round(pnl, 2),
                "regimes_seen": sorted(regimes) if regimes else [],
                "regime_consistency": len(regimes),
            }
        return comparison

    def summary(self):
        scan_data = self.scan_with_ranking()
        hist = self.compare_history(7)
        return {"scan": scan_data, "history": hist}

def format_ranking(ranked):
    lines = ["", "  ASSET SCANNER RANKING", f"  {'='*40}", ""]
    if not ranked:
        lines.append("  No data available")
        return "\n".join(lines)
    for r in ranked:
        medal = {1: "Trophy", 2: "2nd", 3: "3rd"}.get(r["rank"], f"#{r['rank']}")
        lines.append(f"  {medal} {r['name']}")
        lines.append(f"  {'-'*30}")
        sig = r.get("signal", "N/A")
        cls = "BUY" if sig == "BUY" else ("SELL" if sig == "SELL" else "HOLD")
        lines.append(f"  Signal    : {cls}")
        lines.append(f"  Confidence: {r.get('confidence', 0)}%")
        lines.append(f"  Risk      : {r.get('risk', 'N/A').title()}")
        lines.append(f"  RR        : {r.get('rr', 0)}")
        lines.append(f"  Regime    : {r.get('regime', 'N/A')}")
        lines.append(f"  TF        : {r.get('tf_alignment', 'N/A')}")
        lines.append(f"  LTP       : {r.get('ltp', 'N/A')}")
        lines.append(f"  Score     : {r.get('score', 0)}")
        lines.append("")
    return "\n".join(lines)

if __name__ == "__main__":
    import sys
    s = AssetScanner()
    if len(sys.argv) > 1 and sys.argv[1] == "history":
        c = s.compare_history(30)
        print(json.dumps(c, indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "summary":
        sm = s.summary()
        print(json.dumps(sm, indent=2))
    else:
        r = s.scan_with_ranking()
        print(format_ranking(r.get("ranking", [])))
        print(json.dumps(r.get("results", {}), indent=2))
