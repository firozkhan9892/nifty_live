"""yfinance-based market data provider for live/paper trading.

Fetches real OHLCV data from Yahoo Finance using the ``yfinance`` library.
Used automatically in paper, development, and production modes.
"""

from __future__ import annotations

import datetime
from collections.abc import AsyncIterator

from alpha.intelligence.market_data.exceptions import ProviderConnectionError
from alpha.intelligence.market_data.models import Candle, Quote, Tick
from alpha.intelligence.market_data.provider import HistoricalCandleRequest, MarketDataProvider

# Mapping from Project Alpha instrument names to Yahoo Finance tickers
_SYMBOL_MAP: dict[str, str] = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "SENSEX": "^BSESN",
    "INDIAVIX": "^INDIAVIX",
}

# Volume proxy tickers — indices don't carry volume on Yahoo Finance,
# so we overlay volume from the corresponding ETF.
_VOLUME_PROXY_MAP: dict[str, str] = {
    "^NSEI": "NIFTYBEES.NS",
    "^NSEBANK": "BANKNIFTYBEES.NS",
}

# yfinance interval strings keyed by TimeFrame value
_INTERVAL_MAP: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "60m",
    "1d": "1d",
    "1w": "1wk",
}


class YfinanceMarketDataProvider(MarketDataProvider):
    """Market data provider backed by Yahoo Finance.

    Fetches live OHLCV data using the ``yfinance`` library.
    Falls back gracefully when a symbol has no mapping or the
    network is unavailable.
    """

    def __init__(self, symbol_map: dict[str, str] | None = None) -> None:
        self._symbol_map = {**(_SYMBOL_MAP), **(symbol_map or {})}

    def _resolve_ticker(self, instrument: str) -> str:
        """Map a Project Alpha instrument name to a Yahoo Finance ticker."""
        return self._symbol_map.get(instrument, instrument)

    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list[Candle]:
        ticker = self._resolve_ticker(request.instrument)
        yf_interval = _INTERVAL_MAP.get(request.interval.value, "5m")

        try:
            import yfinance as yf

            data = yf.download(
                tickers=ticker,
                interval=yf_interval,
                start=request.from_date,
                end=request.to_date,
                progress=False,
                auto_adjust=True,
                actions=False,
            )
        except Exception as e:
            raise ProviderConnectionError(
                f"Failed to fetch data for {request.instrument} ({ticker}): {e}"
            ) from e

        if data is None or data.empty:
            return []

        candles: list[Candle] = []
        for ts, row in data.iterrows():
            ts_utc = ts.to_pydatetime()
            if ts_utc.tzinfo is None:
                ts_utc = ts_utc.replace(tzinfo=datetime.timezone.utc)

            candle = Candle(
                instrument=request.instrument,
                interval=request.interval,
                open=float(row["Open"].iloc[0]) if hasattr(row["Open"], "iloc") else float(row["Open"]),
                high=float(row["High"].iloc[0]) if hasattr(row["High"], "iloc") else float(row["High"]),
                low=float(row["Low"].iloc[0]) if hasattr(row["Low"], "iloc") else float(row["Low"]),
                close=float(row["Close"].iloc[0]) if hasattr(row["Close"], "iloc") else float(row["Close"]),
                volume=int(row["Volume"].iloc[0]) if "Volume" in row and row["Volume"] is not None else 0,
                timestamp=ts_utc,
                is_complete=True,
            )
            candles.append(candle)

        candles.sort(key=lambda c: c.timestamp)

        # Overlay volume from a proxy ETF when the primary ticker has zero volume
        # (indices like ^NSEI don't carry volume on Yahoo Finance).
        if candles and all(c.volume == 0 for c in candles):
            proxy_ticker = _VOLUME_PROXY_MAP.get(ticker)
            if proxy_ticker:
                try:
                    proxy_data = yf.download(
                        tickers=proxy_ticker,
                        interval=yf_interval,
                        start=request.from_date,
                        end=request.to_date,
                        progress=False,
                        auto_adjust=True,
                        actions=False,
                    )
                    if proxy_data is not None and not proxy_data.empty:
                        # Flatten multi-level columns (yfinance uses them for single tickers too)
                        if hasattr(proxy_data.columns, 'levels') and len(proxy_data.columns.levels) > 1:
                            proxy_data.columns = proxy_data.columns.get_level_values(0)
                        vol_map: dict[datetime.datetime, int] = {}
                        for pts, prow in proxy_data.iterrows():
                            v = prow["Volume"]
                            ts_naive = pts.to_pydatetime()
                            if ts_naive.tzinfo is not None:
                                ts_naive = ts_naive.replace(tzinfo=None)
                            vol_map[ts_naive] = int(v)
                        candles = [
                            Candle(
                                instrument=c.instrument,
                                interval=c.interval,
                                open=c.open,
                                high=c.high,
                                low=c.low,
                                close=c.close,
                                volume=self._match_volume(vol_map, c.timestamp),
                                timestamp=c.timestamp,
                                is_complete=c.is_complete,
                            )
                            for c in candles
                        ]
                except Exception:
                    pass

        return candles

    @staticmethod
    def _match_volume(vol_map: dict[datetime.datetime, int], ts: datetime.datetime) -> int:
        """Find matching volume from proxy data by timestamp (exact or ±5 min)."""
        naive = ts.replace(tzinfo=None)
        vol = vol_map.get(naive)
        if vol is not None:
            return vol
        for dt, v in vol_map.items():
            if abs((dt - naive).total_seconds()) < 300:
                return v
        return 0

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        ticker = self._resolve_ticker(instrument)

        try:
            import yfinance as yf

            tk = yf.Ticker(ticker)
            hist = tk.history(period="2d", interval="5m", progress=False)
            if hist is None or hist.empty:
                return None

            last = hist.iloc[-1]
            ts = hist.index[-1].to_pydatetime()
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=datetime.timezone.utc)

            return Quote(
                instrument=instrument,
                bid_price=float(last["Close"]),
                ask_price=float(last["Close"]),
                bid_quantity=0,
                ask_quantity=0,
                timestamp=ts,
            )
        except Exception:
            return None

    async def subscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> AsyncIterator[Tick]:
        raise NotImplementedError("YfinanceMarketDataProvider does not support tick subscriptions")

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        pass

    async def health_check(self) -> bool:
        try:
            import yfinance as yf

            data = yf.download("^NSEI", period="1d", interval="1d", progress=False, auto_adjust=True)
            return data is not None and not data.empty
        except Exception:
            return False
