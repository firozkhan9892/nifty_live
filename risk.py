import os, json, logging
from datetime import datetime, timezone, timedelta
import numpy as np
import pandas as pd

logging.basicConfig(level=logging.WARNING)
logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "trade_journal.json")

_RISK_STATE_PATH = os.path.join(os.path.dirname(__file__), "risk_state.json")


class RiskManager:
    def __init__(self, config):
        self.cfg = config
        self._state = self._load_state()
        self._today = datetime.now(IST).strftime("%Y-%m-%d")
        self._reset_if_new_day()

    def _load_state(self):
        if os.path.exists(_RISK_STATE_PATH):
            try:
                with open(_RISK_STATE_PATH) as f:
                    return json.load(f)
            except Exception:
                pass
        return self._default_state()

    def _default_state(self):
        return {
            "date": datetime.now(IST).strftime("%Y-%m-%d"),
            "daily_pnl_pct": 0.0,
            "daily_trade_count": 0,
            "consecutive_losses": 0,
            "circuit_breaker_active": False,
            "circuit_breaker_reason": "",
            "conf_stability_flag": False,
            "last_conf": None,
        }

    def _save_state(self):
        try:
            with open(_RISK_STATE_PATH, "w") as f:
                json.dump(self._state, f, indent=2)
        except Exception as e:
            logger.warning(f"Risk state save: {e}")

    def _reset_if_new_day(self):
        if self._state.get("date") != self._today:
            self._state = self._default_state()
            self._state["date"] = self._today
            self._save_state()

    def _load_journal(self):
        if os.path.exists(JOURNAL_PATH):
            try:
                with open(JOURNAL_PATH) as f:
                    return json.load(f)
            except Exception:
                pass
        return {"trades": [], "correct": 0, "wrong": 0, "pending": 0}

    def _today_trades(self):
        data = self._load_journal()
        return [t for t in data["trades"] if t.get("date") == self._today]

    def update_pnl(self, trade_pnl_pct=None, trade_status=None):
        if trade_status == "correct":
            self._state["consecutive_losses"] = 0
        elif trade_status == "wrong":
            self._state["consecutive_losses"] = self._state.get("consecutive_losses", 0) + 1

        today = self._today_trades()
        closed = [t for t in today if t.get("pnl_pct") is not None]
        total = sum(t["pnl_pct"] for t in closed if t["pnl_pct"] is not None)
        self._state["daily_pnl_pct"] = round(total, 2)
        self._state["daily_trade_count"] = len([t for t in today if t["status"] != "pending"])
        self._save_state()

    # --- Dynamic Position Sizing ---

    def compute_atr_pct(self, df):
        if df is None or len(df) < 14:
            return None
        high, low, close = df["high"], df["low"], df["close"]
        tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
        atr = tr.rolling(14).mean().iloc[-1]
        price = float(close.iloc[-1])
        return atr / price * 100 if price > 0 else None

    def position_size_from_atr(self, atr_pct, base_pct=100):
        if not self.cfg.ATR_POSITION_SCALE_ENABLED or atr_pct is None:
            return base_pct
        thresh = self.cfg.ATR_VOLATILITY_THRESHOLD
        if atr_pct <= thresh:
            return base_pct
        scale = max(25, base_pct * thresh / atr_pct)
        return round(scale, 1)

    def kelly_fraction(self):
        if not self.cfg.KELLY_ENABLED:
            return 1.0
        wr = self.cfg.KELLY_WIN_RATE
        aw = self.cfg.KELLY_AVG_WIN
        al = self.cfg.KELLY_AVG_LOSS
        if wr <= 0 or aw <= 0 or al <= 0:
            data = self._load_journal()
            executed = [t for t in data["trades"] if t["status"] in ("correct", "wrong")]
            if not executed:
                return 1.0
            wins = [abs(t["pnl_pct"]) for t in executed if t["status"] == "correct" and t.get("pnl_pct")]
            losses = [abs(t["pnl_pct"]) for t in executed if t["status"] == "wrong" and t.get("pnl_pct")]
            wr = len(wins) / len(executed) if executed else 0
            aw = np.mean(wins) if wins else 0
            al = np.mean(losses) if losses else 1.0
        if al == 0:
            return 1.0
        kelly = wr - (1 - wr) * (aw / al) if aw > 0 else 0
        if aw < al:
            kelly = 0
        kelly = max(0, min(self.cfg.KELLY_MAX_FRACTION, kelly))
        return round(kelly, 3)

    def final_position_size(self, base_pct, atr_pct=None):
        pct = float(base_pct)
        atr_size = self.position_size_from_atr(atr_pct, pct)
        kelly = self.kelly_fraction()
        final = atr_size * kelly
        final = max(10, min(100, final))
        return round(final, 1), {
            "base_pct": base_pct,
            "atr_size": atr_size,
            "kelly": kelly,
            "final_pct": final,
            "atr_pct": atr_pct,
        }

    # --- Portfolio-Level Limits ---

    def check_daily_loss(self):
        if self._state.get("daily_pnl_pct", 0) <= -self.cfg.MAX_DAILY_LOSS_PCT:
            return False, f"Daily loss {self._state['daily_pnl_pct']:.1f}% <= -{self.cfg.MAX_DAILY_LOSS_PCT}%"
        return True, ""

    def check_concurrent_trades(self):
        data = self._load_journal()
        pending = [t for t in data["trades"] if t["status"] == "pending"]
        today_pending = [t for t in pending if t.get("date") == self._today]
        if len(today_pending) >= self.cfg.MAX_CONCURRENT_TRADES:
            return False, f"{len(today_pending)} concurrent trades >= {self.cfg.MAX_CONCURRENT_TRADES}"
        return True, ""

    def check_consecutive_losses(self):
        cons = self._state.get("consecutive_losses", 0)
        if cons >= self.cfg.MAX_CONSECUTIVE_LOSSES:
            action = self.cfg.CONS_LOSS_ACTION
            if action == "pause_day":
                return False, f"{cons} consecutive losses → paused for day"
            elif action == "halve_position":
                return True, f"halve"  # caller should reduce position
        return True, ""

    # --- Circuit Breakers ---

    def check_volatility_circuit(self, atr_pct, df):
        if not self.cfg.VOLATILITY_CIRCUIT_ENABLED or atr_pct is None:
            return True, ""
        if self._state.get("circuit_breaker_active"):
            return False, self._state.get("circuit_breaker_reason", "Circuit breaker active")

        if df is None or len(df) < 30:
            return True, ""
        high, low, close = df["high"], df["low"], df["close"]
        tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
        atr_series = tr.rolling(14).mean()
        recent_avg = atr_series.iloc[-30:-14].mean() if len(atr_series) >= 30 else atr_series.mean()
        current_atr = atr_series.iloc[-1]
        if recent_avg > 0 and current_atr > recent_avg * self.cfg.VOLATILITY_CIRCUIT_MULTIPLE:
            self._state["circuit_breaker_active"] = True
            self._state["circuit_breaker_reason"] = f"ATR {current_atr:.1f} > {self.cfg.VOLATILITY_CIRCUIT_MULTIPLE}x avg {recent_avg:.1f}"
            self._save_state()
            return False, self._state["circuit_breaker_reason"]
        return True, ""

    def check_confidence_stability(self, current_conf):
        if not self.cfg.CONF_STABILITY_ENABLED:
            return True, ""
        last_conf = self._state.get("last_conf")
        if last_conf is not None and abs(current_conf - last_conf) > self.cfg.CONF_STABILITY_MAX_SWING:
            self._state["conf_stability_flag"] = True
            self._save_state()
            return False, f"Confidence swing {last_conf:.0f}→{current_conf:.0f} > {self.cfg.CONF_STABILITY_MAX_SWING}pts"
        self._state["last_conf"] = round(current_conf, 1)
        self._state["conf_stability_flag"] = False
        self._save_state()
        return True, ""

    # --- Composite Check ---

    def can_trade(self, df, adjusted_conf, atr_pct=None):
        blocks = []
        halve = False

        ok, reason = self.check_daily_loss()
        if not ok:
            blocks.append(reason)

        ok, reason = self.check_concurrent_trades()
        if not ok:
            blocks.append(reason)

        ok, reason = self.check_consecutive_losses()
        if not ok:
            blocks.append(reason)
        elif reason == "halve":
            halve = True

        ok, reason = self.check_volatility_circuit(atr_pct, df)
        if not ok:
            blocks.append(reason)

        ok, reason = self.check_confidence_stability(adjusted_conf)
        if not ok:
            blocks.append(reason)

        return blocks, halve

    def reset_circuit_breaker(self):
        self._state["circuit_breaker_active"] = False
        self._state["circuit_breaker_reason"] = ""
        self._save_state()

    # --- Reporting ---

    def get_report(self):
        today_trades = self._today_trades()
        pending = [t for t in today_trades if t["status"] == "pending"]
        closed = [t for t in today_trades if t["status"] in ("correct", "wrong")]
        blocked = self._load_journal().get("_risk_blocked_today", [])
        return {
            "date": self._today,
            "daily_pnl_pct": self._state.get("daily_pnl_pct", 0),
            "daily_trade_count": self._state.get("daily_trade_count", 0),
            "pending_trades": len(pending),
            "closed_trades": len(closed),
            "consecutive_losses": self._state.get("consecutive_losses", 0),
            "circuit_breaker": self._state.get("circuit_breaker_active", False),
            "circuit_breaker_reason": self._state.get("circuit_breaker_reason", ""),
            "conf_stability_flag": self._state.get("conf_stability_flag", False),
            "last_conf": self._state.get("last_conf"),
            "atr_pct": None,
            "position_details": {},
            "kelly_fraction": self.kelly_fraction(),
        }

    def log_blocked(self, reason):
        data = self._load_journal()
        if "_risk_blocked_today" not in data:
            data["_risk_blocked_today"] = []
        data["_risk_blocked_today"].append({
            "time": datetime.now(IST).strftime("%H:%M"),
            "reason": reason,
        })
        try:
            tmp = JOURNAL_PATH + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f, indent=2)
            import shutil
            shutil.move(tmp, JOURNAL_PATH)
        except Exception as e:
            logger.warning(f"Risk log_blocked: {e}")
