import numpy as np
import pandas as pd
import logging
from datetime import datetime, timedelta
import os
import cloudscraper
import json

logger = logging.getLogger(__name__)

_OPTIONS_CACHE = None
_OPTIONS_CACHE_TIME = None
_CACHE_DURATION = 120  # seconds

_SCRAPER = None
_SCRAPER_COOKIED = False

_OPTIONS_FEATURES_CACHE = {}  # date string -> features dict
_OPTIONS_HIST_CACHE = {}  # historical feature cache


def _get_scraper():
    global _SCRAPER, _SCRAPER_COOKIED
    if _SCRAPER is None:
        _SCRAPER = cloudscraper.create_scraper()
        _SCRAPER.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        })
        _SCRAPER_COOKIED = False
    if not _SCRAPER_COOKIED:
        try:
            _SCRAPER.get("https://www.nseindia.com/option-chain", timeout=15)
            _SCRAPER_COOKIED = True
        except Exception as e:
            logger.warning(f"NSE session init failed: {e}")
    return _SCRAPER


def _from_env_override():
    pcr = os.getenv("OPTIONS_PCR")
    iv = os.getenv("OPTIONS_IV")
    if pcr:
        try:
            pcr_val = float(pcr)
            iv_val = float(iv) if iv else 15.0
            return pcr_val, iv_val
        except:
            pass
    return None, None


def _fetch_contract_info(symbol="NIFTY"):
    scraper = _get_scraper()
    try:
        r = scraper.get(
            f"https://www.nseindia.com/api/option-chain-contract-info?symbol={symbol}",
            timeout=15
        )
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        logger.warning(f"Contract info fetch failed: {e}")
    return None


def _resolve_expiry(symbol="NIFTY", target_date=None):
    info = _fetch_contract_info(symbol)
    if info is None:
        return None
    expiries = info.get("expiryDates", [])
    if not expiries:
        return None
    if target_date is None:
        return expiries[0]
    target = pd.Timestamp(target_date)
    for exp in expiries:
        exp_dt = pd.Timestamp(exp)
        if exp_dt >= target:
            return exp
    return expiries[-1]


def _fetch_live_v3(symbol="NIFTY", expiry=None):
    scraper = _get_scraper()
    if expiry is None:
        expiry = _resolve_expiry(symbol)
        if expiry is None:
            return None
    try:
        url = f"https://www.nseindia.com/api/option-chain-v3?symbol={symbol}&expiry={expiry}"
        r = scraper.get(url, timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        logger.warning(f"v3 fetch failed: {e}")
    return None


def _compute_features_from_chain(chain_data, ltp):
    if chain_data is None:
        return _default_features()

    records = chain_data.get("records", {})
    data_list = records.get("data", [])
    underlying = records.get("underlyingValue", ltp)
    strike_prices = records.get("strikePrices", [])
    filtered = chain_data.get("filtered", {})

    if not data_list:
        return _default_features()

    calls = []
    puts = []
    for item in data_list:
        strike = item.get("strikePrice", 0)
        ce = item.get("CE")
        pe = item.get("PE")
        if ce and isinstance(ce, dict) and ce.get("openInterest", 0) > 0:
            calls.append({
                "strike": strike,
                "openInterest": ce.get("openInterest", 0),
                "volume": ce.get("totalTradedVolume", 0),
                "iv": ce.get("impliedVolatility", 0) / 100.0 if ce.get("impliedVolatility") else 0.15,
                "ltp": ce.get("lastPrice", 0),
            })
        if pe and isinstance(pe, dict) and pe.get("openInterest", 0) > 0:
            puts.append({
                "strike": strike,
                "openInterest": pe.get("openInterest", 0),
                "volume": pe.get("totalTradedVolume", 0),
                "iv": pe.get("impliedVolatility", 0) / 100.0 if pe.get("impliedVolatility") else 0.15,
                "ltp": pe.get("lastPrice", 0),
            })

    if not calls and not puts:
        return _default_features()

    df_calls = pd.DataFrame(calls) if calls else pd.DataFrame(columns=["strike", "openInterest", "volume", "iv", "ltp"])
    df_puts = pd.DataFrame(puts) if puts else pd.DataFrame(columns=["strike", "openInterest", "volume", "iv", "ltp"])

    spot = ltp if ltp else underlying

    # --- PCR ---
    total_call_oi = df_calls["openInterest"].sum() if not df_calls.empty else 0
    total_put_oi = df_puts["openInterest"].sum() if not df_puts.empty else 0
    pcr = total_put_oi / total_call_oi if total_call_oi > 0 else 1.0

    # --- Near-the-money PCR (within +/-2% of spot) ---
    band_low = spot * 0.98
    band_high = spot * 1.02
    near_calls = df_calls[df_calls["strike"].between(band_low, band_high)] if not df_calls.empty else pd.DataFrame()
    near_puts = df_puts[df_puts["strike"].between(band_low, band_high)] if not df_puts.empty else pd.DataFrame()
    near_call_oi = near_calls["openInterest"].sum() if not near_calls.empty else 0
    near_put_oi = near_puts["openInterest"].sum() if not near_puts.empty else 0
    pcr_near = near_put_oi / near_call_oi if near_call_oi > 0 else pcr

    # --- PCR Volume ---
    total_call_vol = df_calls["volume"].sum() if not df_calls.empty else 0
    total_put_vol = df_puts["volume"].sum() if not df_puts.empty else 0
    pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 1.0

    # --- Max Pain ---
    max_pain = _compute_max_pain(data_list)
    dist_max_pain_pct = (spot - max_pain) / spot * 100 if max_pain != 0 else 0

    # --- IV Skew (ATM put IV - ATM call IV) ---
    combined = []
    for item in data_list:
        strike = item.get("strikePrice", 0)
        ce = item.get("CE")
        pe = item.get("PE")
        if ce:
            combined.append({"strike": strike, "type": "CE", "iv": ce.get("impliedVolatility", 0) / 100.0, "dist": abs(strike - spot)})
        if pe:
            combined.append({"strike": strike, "type": "PE", "iv": pe.get("impliedVolatility", 0) / 100.0, "dist": abs(strike - spot)})
    iv_skew = 0.0
    if combined:
        df_c = pd.DataFrame(combined)
        # ATM = minimum distance to spot
        atm_mask = df_c.groupby("type")["dist"].idxmin()
        atm_items = df_c.loc[atm_mask]
        atm_put_iv = atm_items.loc[atm_items["type"] == "PE", "iv"].values
        atm_call_iv = atm_items.loc[atm_items["type"] == "CE", "iv"].values
        if len(atm_put_iv) > 0 and len(atm_call_iv) > 0:
            iv_skew = float(atm_put_iv[0]) - float(atm_call_iv[0])

    # --- OI Concentration (highest OI strikes near spot) ---
    dist_oi_call_pct = 0.0
    dist_oi_put_pct = 0.0
    if not df_calls.empty:
        near_band = df_calls[df_calls["strike"].between(spot * 0.95, spot * 1.05)]
        if not near_band.empty:
            max_oi_call_strike = near_band.loc[near_band["openInterest"].idxmax(), "strike"]
            dist_oi_call_pct = (max_oi_call_strike - spot) / spot * 100
    if not df_puts.empty:
        near_band = df_puts[df_puts["strike"].between(spot * 0.95, spot * 1.05)]
        if not near_band.empty:
            max_oi_put_strike = near_band.loc[near_band["openInterest"].idxmax(), "strike"]
            dist_oi_put_pct = (max_oi_put_strike - spot) / spot * 100

    # --- IV Percentile (trailing 60-day percentile of ATM IV) ---
    # Calculated only in live mode when we have trailing data
    iv_percentile = 0.0

    features = {
        "pcr": round(pcr, 4),
        "pcr_near": round(pcr_near, 4),
        "pcr_vol": round(pcr_vol, 4),
        "dist_max_pain_pct": round(dist_max_pain_pct, 4),
        "iv_skew": round(iv_skew, 4),
        "iv_percentile": round(iv_percentile, 4),
        "dist_oi_call_pct": round(dist_oi_call_pct, 4),
        "dist_oi_put_pct": round(dist_oi_put_pct, 4),
        "call_oi_total": int(total_call_oi),
        "put_oi_total": int(total_put_oi),
    }
    return features


def _compute_max_pain(data_list):
    max_pain = 0
    max_loss = -1
    for item in data_list:
        strike = item.get("strikePrice", 0)
        if strike == 0:
            continue
        loss = 0
        ce = item.get("CE", {})
        pe = item.get("PE", {})
        call_oi = ce.get("openInterest", 0) if ce else 0
        put_oi = pe.get("openInterest", 0) if pe else 0
        for other in data_list:
            os_ = other.get("strikePrice", 0)
            if os_ <= strike:
                loss += (strike - os_) * (other.get("PE", {}) or {}).get("openInterest", 0)
            if os_ >= strike:
                loss += (os_ - strike) * (other.get("CE", {}) or {}).get("openInterest", 0)
        if loss > max_loss:
            max_loss = loss
            max_pain = strike
    return max_pain


def _default_features():
    return {
        "pcr": 1.0, "pcr_near": 1.0, "pcr_vol": 1.0,
        "dist_max_pain_pct": 0.0, "iv_skew": 0.0, "iv_percentile": 0.0,
        "dist_oi_call_pct": 0.0, "dist_oi_put_pct": 0.0,
        "call_oi_total": 0, "put_oi_total": 0,
    }


def fetch_options_features(ltp=None, timestamp=None):
    if ltp is None:
        return _default_features()

    pcr_manual, iv_manual = _from_env_override()
    if pcr_manual is not None:
        return _default_features()

    date_key = "live"
    ts_parsed = None
    if timestamp is not None:
        ts_parsed = pd.Timestamp(timestamp)
        date_key = ts_parsed.strftime("%Y-%m-%d")

    if date_key in _OPTIONS_FEATURES_CACHE:
        return _OPTIONS_FEATURES_CACHE[date_key]

    is_live = False
    if date_key == "live":
        is_live = True
    elif ts_parsed is not None:
        try:
            if ts_parsed.tz is None:
                now = datetime.now()
            else:
                now = datetime.now(ts_parsed.tz)
            is_live = abs((now - ts_parsed.to_pydatetime()).days) <= 1
        except Exception:
            is_live = False

    if is_live:
        chain = _fetch_live_v3()
        features = _compute_features_from_chain(chain, ltp)
    else:
        # Only live data available; historical will use defaults
        features = _default_features()

    _OPTIONS_FEATURES_CACHE[date_key] = features
    return features


# Legacy interface for backward compatibility
def compute_options_bias(ltp=None):
    if ltp is None:
        return 0.0

    pcr_manual, iv_manual = _from_env_override()
    if pcr_manual is not None:
        if pcr_manual > 1.3:
            return -0.4
        elif pcr_manual < 0.75:
            return 0.4
        return 0.0

    global _OPTIONS_CACHE, _OPTIONS_CACHE_TIME
    now = datetime.now()
    if _OPTIONS_CACHE is None or _OPTIONS_CACHE_TIME is None or (now - _OPTIONS_CACHE_TIME).seconds >= _CACHE_DURATION:
        chain = _fetch_live_v3()
        _OPTIONS_CACHE = chain
        _OPTIONS_CACHE_TIME = now

    if _OPTIONS_CACHE is None:
        return 0.0

    features = _compute_features_from_chain(_OPTIONS_CACHE, ltp)
    score = 0.0
    pcr = features["pcr"]
    if pcr > 1.4:
        score -= 1.5
    elif pcr > 1.2:
        score -= 0.5
    elif pcr < 0.7:
        score += 1.5
    elif pcr < 0.85:
        score += 0.5

    pcr_vol = features["pcr_vol"]
    if pcr_vol > 1.5:
        score -= 1.0
    elif pcr_vol < 0.6:
        score += 1.0

    iv_skew = features["iv_skew"]
    if iv_skew > 0.05:
        score -= 1.0
    elif iv_skew > 0.02:
        score -= 0.3
    elif iv_skew < -0.05:
        score += 1.0
    elif iv_skew < -0.02:
        score += 0.3

    dist = features["dist_max_pain_pct"]
    if dist > 1.0:
        score -= 0.8
    elif dist > 0.5:
        score -= 0.3
    elif dist < -1.0:
        score += 0.8
    elif dist < -0.5:
        score += 0.3

    return np.clip(score / 12, -1.0, 1.0)


def get_option_feature_names():
    return [
        "pcr", "pcr_near", "pcr_vol",
        "dist_max_pain_pct", "iv_skew", "iv_percentile",
        "dist_oi_call_pct", "dist_oi_put_pct",
    ]


# --- Forward-testing logger ---
_OPTIONS_LOG_PATH = os.path.join(os.path.dirname(__file__), "data", "options_ft_log.csv")


_LOG_COOLDOWN_MINUTES = 25


def _can_log_snapshot():
    """Check if enough time has passed since last options log entry."""
    if not os.path.exists(_OPTIONS_LOG_PATH):
        return True
    try:
        df = pd.read_csv(_OPTIONS_LOG_PATH)
        if df.empty:
            return True
        last_ts = df["timestamp"].iloc[-1]
        last_dt = datetime.strptime(last_ts, "%Y-%m-%d %H:%M:%S")
        elapsed = (datetime.now() - last_dt).total_seconds() / 60
        return elapsed >= _LOG_COOLDOWN_MINUTES
    except Exception:
        return True


def log_options_snapshot(ltp, direction, confidence, features_dict, outcome=None):
    """Append one row to the forward-testing CSV log.

    Columns: timestamp, ltp, direction, confidence, pcr, pcr_near, pcr_vol,
             dist_max_pain_pct, iv_skew, iv_percentile, dist_oi_call_pct,
             dist_oi_put_pct, outcome
    """
    if not _can_log_snapshot():
        return
    row = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ltp": ltp,
        "direction": direction,
        "confidence": confidence,
        "outcome": outcome or "",
    }
    for k in get_option_feature_names():
        row[k] = features_dict.get(k, 0)

    df_new = pd.DataFrame([row])
    try:
        if os.path.exists(_OPTIONS_LOG_PATH):
            df_existing = pd.read_csv(_OPTIONS_LOG_PATH)
            df_all = pd.concat([df_existing, df_new], ignore_index=True)
        else:
            df_all = df_new
        df_all.to_csv(_OPTIONS_LOG_PATH, index=False)
    except Exception as e:
        logger.warning(f"Options log write failed: {e}")


def get_options_log_path():
    return _OPTIONS_LOG_PATH
