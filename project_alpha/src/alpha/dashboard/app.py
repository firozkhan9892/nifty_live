"""Streamlit dashboard for Project Alpha research monitoring.

Usage:
    streamlit run src/alpha/dashboard/app.py
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import streamlit as st
import yfinance as yf

logger = logging.getLogger(__name__)

st.set_page_config(
    page_title="Project Alpha — Research Dashboard",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_LABEL_MAP: dict[float, str] = {0.0: "DOWN", 1.0: "FLAT", 2.0: "UP"}

_TICKERS = {
    "^NSEI": "NIFTY 50",
    "^NSEBANK": "BANK NIFTY",
    "^BSESN": "SENSEX",
}

# ---------------------------------------------------------------------------
# Cached data helpers
# ---------------------------------------------------------------------------


@st.cache_data(ttl=60)
def get_ticker_data() -> dict[str, dict[str, float]]:
    """Fetch latest close prices and changes for tracked indices."""
    try:
        data = yf.download(list(_TICKERS.keys()), period="5d", interval="1d", auto_adjust=True)
        close = data["Close"]
        last_row = close.iloc[-1]
        prev_row = close.iloc[-2]
    except Exception:
        return {}
    result: dict[str, dict[str, float]] = {}
    for sym, name in _TICKERS.items():
        try:
            l = float(last_row[sym])
            p = float(prev_row[sym])
            chg = l - p
            chg_pct = chg / p * 100.0
            result[name] = {"price": l, "change": chg, "change_pct": chg_pct}
        except Exception:
            continue
    return result


@st.cache_data(ttl=300)
def get_model_registry_list() -> list[dict[str, Any]]:
    """Return real (non-test) models from the registry."""
    from alpha.ml.registry import ModelRegistry

    registry = ModelRegistry()
    rows: list[dict[str, Any]] = []
    for mid in sorted(registry.list_models(), reverse=True):
        try:
            meta = registry.load_metadata(mid)
        except Exception:
            continue
        if meta.n_train_samples <= 10:
            continue
        metrics: dict[str, Any] = {}
        try:
            metrics = registry.load_metrics(mid)
        except Exception:
            pass
        train_m = metrics.get("train", {})
        test_m = metrics.get("test", {})
        rows.append({
            "Model ID": mid[:12],
            "Type": meta.model_type,
            "Instrument": meta.instrument,
            "Features": meta.n_features,
            "Train": meta.n_train_samples,
            "Test": meta.n_test_samples,
            "Train Acc": f"{train_m.get('accuracy', 0):.4f}" if "accuracy" in train_m else "",
            "Test Acc": f"{test_m.get('accuracy', 0):.4f}" if "accuracy" in test_m else "",
            "Test F1": f"{test_m.get('f1', 0):.4f}" if "f1" in test_m else "",
            "Trained": meta.training_date[:19] if meta.training_date else "",
        })
    return rows


@st.cache_data(ttl=300)
def get_latest_model_id() -> str | None:
    """Return the most recently trained real model ID."""
    from alpha.ml.registry import ModelRegistry

    registry = ModelRegistry()
    best = None
    best_date = ""
    for mid in registry.list_models():
        try:
            meta = registry.load_metadata(mid)
        except Exception:
            continue
        if meta.n_train_samples <= 10:
            continue
        d = meta.training_date or mid
        if d > best_date:
            best_date = d
            best = mid
    return best


@st.cache_data(ttl=300)
def get_latest_predictions() -> list[dict[str, Any]] | None:
    """Fetch fresh data and run prediction with the latest real model."""
    mid = get_latest_model_id()
    if not mid:
        return None

    from alpha.cli.bootstrap import _init_market_data
    from alpha.common.utils import utc_now
    from alpha.infrastructure.config.loader import load_config
    from alpha.intelligence.features.pipeline import build_default_pipeline
    from alpha.intelligence.market_data.models import TimeFrame
    from alpha.intelligence.market_data.provider import HistoricalCandleRequest
    from alpha.ml.models import DatasetConfig
    from alpha.ml.pipeline import MLPipeline

    try:
        config = load_config()
    except Exception:
        return None
    provider = _init_market_data(config)
    if provider is None:
        return None

    symbols = config.runtime.symbols or ["NIFTY"]
    symbol = symbols[0]

    import asyncio

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        to_dt = utc_now()
        from_dt = to_dt - timedelta(days=90)
        request = HistoricalCandleRequest(
            instrument=symbol,
            interval=TimeFrame.D1,
            from_date=from_dt,
            to_date=to_dt,
        )
        candles = loop.run_until_complete(provider.get_historical_candles(request))
    finally:
        loop.close()

    if not candles:
        return None

    try:
        pipeline, _ = build_default_pipeline(instrument=symbol, timeframe=TimeFrame.D1)
        feature_set = pipeline.run(candles, instrument=symbol)

        # Exclude features that are NaN for every row (broken calculators)
        clean_features = [
            n for n in feature_set.feature_names
            if not all(v.features.get(n) != v.features.get(n) for v in feature_set.vectors)
        ]

        # Filter to only clean features and drop vectors with any NaN
        from alpha.intelligence.features.models import FeatureVector as FV, FeatureSet as FS
        import numpy as np
        valid = []
        for v in feature_set.vectors:
            feats = {k: v.features[k] for k in clean_features if k in v.features}
            if all(np.isfinite(val) for val in feats.values()):
                valid.append(FV(timestamp=v.timestamp, features=feats))
        if not valid:
            return None

        filtered_set = FS(instrument=symbol, timeframe=TimeFrame.D1.value, vectors=valid)

        ml_pipeline = MLPipeline()
        result = ml_pipeline.predict(mid, filtered_set)
    except Exception:
        return None

    rows: list[dict[str, Any]] = []
    n = len(result.predictions)
    for i in range(n):
        label = result.predictions[i]
        prob = result.probabilities[i] if result.probabilities else None
        ts = result.timestamps[i]
        rows.append({
            "Date": ts.date() if hasattr(ts, "date") else str(ts),
            "Signal": _LABEL_MAP.get(label, f"{label:.0f}"),
            "Confidence": f"{prob:.2%}" if prob is not None else "",
        })
    return rows


@st.cache_data(ttl=300)
def get_news_headlines() -> list[dict[str, Any]]:
    """Fetch recent headlines with sentiment scores."""
    from alpha.intelligence.features.news_sentiment import fetch_headlines, score_headline

    headlines = fetch_headlines(max_age_hours=48)
    now = datetime.now(timezone.utc)
    rows: list[dict[str, Any]] = []
    for h in headlines:
        compound, _ = score_headline(h["text"])
        dt = h.get("dt") or h.get("date")
        if isinstance(dt, datetime):
            delta = now - dt
            if delta < timedelta(hours=1):
                rel = f"{int(delta.total_seconds() / 60)}m ago"
            elif delta < timedelta(hours=24):
                rel = f"{int(delta.total_seconds() / 3600)}h ago"
            else:
                rel = f"{int(delta.days)}d ago"
        elif isinstance(dt, date):
            rel = dt.isoformat()
        else:
            rel = "recent"
        rows.append({
            "text": h["text"][:120],
            "score": compound,
            "label": "POSITIVE" if compound > 0.3 else "NEGATIVE" if compound < -0.3 else "NEUTRAL",
            "time": rel,
        })
    return rows


def get_safety_flags() -> dict[str, Any]:
    """Read safety flags from config."""
    try:
        from alpha.infrastructure.config.loader import load_config
        config = load_config()
        live = config.angel_one.enable_live_trading if hasattr(config, "angel_one") else False
        mode = config.system.mode if hasattr(config, "system") else "unknown"
        return {"mode": mode, "enable_live_trading": live, "live_orders_blocked": not live}
    except Exception:
        return {"mode": "unknown", "enable_live_trading": False, "live_orders_blocked": True}


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def main() -> None:
    # RESEARCH MODE banner
    st.markdown(
        "<h1 style='text-align: center; color: #e74c3c;'>⚠ RESEARCH MODE — "
        "not validated for live trading ⚠</h1>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<p style='text-align: center; color: #888;'>"
        "Model shows only +2.6% over FLAT baseline on historical NIFTY daily data. "
        "Use for research/scaffold purposes only.</p>",
        unsafe_allow_html=True,
    )
    st.divider()

    # -----------------------------------------------------------------------
    # Market Overview — ticker row
    # -----------------------------------------------------------------------
    st.subheader("📈 Market Overview")
    flags = get_safety_flags()
    tickers = get_ticker_data()

    tcols = st.columns(4)
    for i, (name, info) in enumerate(tickers.items()):
        with tcols[i]:
            chg = info["change"]
            st.metric(
                label=name,
                value=f"{info['price']:,.2f}",
                delta=f"{chg:+.2f} ({info['change_pct']:+.2f}%)",
                delta_color="normal",
            )

    with tcols[-1]:
        live_status = "🔴 OFF" if flags["live_orders_blocked"] else "🟢 ON"
        st.metric("Live Trading", live_status)

    # -----------------------------------------------------------------------
    # Main content + news sidebar
    # -----------------------------------------------------------------------
    main_col, news_col = st.columns([3, 1])

    with main_col:
        st.subheader("📦 Model Registry")
        models = get_model_registry_list()
        if models:
            st.dataframe(
                models,
                use_container_width=True,
                hide_index=True,
                column_order=[
                    "Model ID", "Type", "Instrument", "Features",
                    "Train", "Test", "Train Acc", "Test Acc", "Test F1", "Trained",
                ],
            )
        else:
            st.info("No real trained models found (entries with >10 samples).")

        st.subheader("🔮 Latest Signal")
        mid = get_latest_model_id()
        if mid:
            try:
                from alpha.ml.registry import ModelRegistry
                meta = ModelRegistry().load_metadata(mid)
                st.caption(
                    f"Model: {meta.model_type} / {meta.instrument} "
                    f"({meta.n_features} features, trained {meta.training_date[:19]})"
                )
            except Exception:
                pass

        preds = get_latest_predictions()
        if preds:
            last = preds[-1]
            label = last["Signal"]
            c_col1, c_col2, c_col3 = st.columns(3)
            with c_col1:
                st.metric("Signal", label)
            with c_col2:
                st.metric("Confidence", last["Confidence"])
            with c_col3:
                st.metric("Predictions", len(preds))
            st.dataframe(
                preds,
                use_container_width=True,
                hide_index=True,
                column_order=["Date", "Signal", "Confidence"],
            )
        else:
            st.warning("Could not generate predictions. Ensure a model exists and market data is available.")

    with news_col:
        st.markdown("### 📰 Headlines")
        headlines = get_news_headlines()
        if headlines:
            st.caption(f"{len(headlines)} headlines (48h)")
            for h in headlines[:15]:
                c = {"POSITIVE": "#2ecc71", "NEGATIVE": "#e74c3c", "NEUTRAL": "#888"}[h["label"]]
                st.markdown(
                    f"<div style='margin-bottom: 10px; padding: 8px; "
                    f"border-left: 3px solid {c}; border-radius: 4px; font-size: 0.85em;'>"
                    f"<div style='color: {c}; font-weight: bold;'>{h['label']} ({h['score']:+.3f})</div>"
                    f"<div>{h['text'][:100]}</div>"
                    f"<div style='color: #888; font-size: 0.8em;'>{h['time']}</div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
        else:
            st.info("No headlines")

    # -----------------------------------------------------------------------
    # Footer
    # -----------------------------------------------------------------------
    st.divider()
    st.caption(
        f"Project Alpha — Research Dashboard  |  "
        f"Last refreshed: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}  |  "
        "Auto-refreshes every 5 minutes"
    )


if __name__ == "__main__":
    main()
