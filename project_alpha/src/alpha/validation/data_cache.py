"""Historical market data cache.

Downloads NIFTY daily data via yfinance, caches to CSV,
and provides automatic refresh based on configurable TTL.

Usage::

    cache = NiftyDataCache()
    candles = cache.load()                    # load from cache or download
    candles = cache.load(force_refresh=True)  # force fresh download
"""

from __future__ import annotations

import datetime
import logging
import os
import time
from pathlib import Path
from typing import Any

import pandas as pd

from alpha.intelligence.market_data.models import Candle, TimeFrame

logger = logging.getLogger(__name__)

_DEFAULT_CSV = "data/raw/nifty_daily.csv"
_SYMBOL_MAP = {
    "NIFTY": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
}
_VOLUME_PROXY = {
    "^NSEI": "NIFTYBEES.NS",
    "^NSEBANK": "BANKNIFTYBEES.NS",
}
_REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}


class DataCacheError(Exception):
    """Raised when data cannot be loaded from cache or download."""


class NiftyDataCache:
    """Download and cache historical NIFTY data."""

    def __init__(
        self,
        csv_path: str = _DEFAULT_CSV,
        ttl_hours: float = 24.0,
        symbol: str = "NIFTY",
    ) -> None:
        self._csv_path = Path(csv_path)
        self._ttl_seconds = ttl_hours * 3600
        self._symbol = symbol
        self._yahoo_symbol = _SYMBOL_MAP.get(symbol, symbol)

    @property
    def csv_path(self) -> Path:
        return self._csv_path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load(
        self,
        start_date: datetime.date = datetime.date(2018, 1, 1),
        end_date: datetime.date | None = None,
        force_refresh: bool = False,
    ) -> list[Candle]:
        """Load historical data, downloading if cache is stale or missing.

        Args:
            start_date: Earliest date to include.
            end_date: Latest date to include (defaults to today).
            force_refresh: If True, always download fresh data.

        Returns:
            Chronologically sorted list of Candle objects.

        Raises:
            DataCacheError: If no data can be loaded (no cache and download failed).
        """
        if end_date is None:
            end_date = datetime.date.today()

        if not force_refresh and self._is_cache_valid():
            logger.info("Loading data from cache: %s", self._csv_path)
            df = self._load_csv()
            if df is not None and not df.empty:
                candles = self._to_candles(df)
                candles = self._filter_dates(candles, start_date, end_date)
                if candles:
                    logger.info("Loaded %d candles from cache", len(candles))
                    return candles
            logger.warning("Cache invalid or empty, attempting download")

        try:
            df = self._download(start_date, end_date)
            self._save_csv(df)
            candles = self._to_candles(df)
            candles = self._filter_dates(candles, start_date, end_date)
            logger.info("Downloaded and cached %d candles", len(candles))
            return candles
        except Exception as e:
            logger.warning("Download failed: %s", e)
            if self._csv_path.exists():
                logger.warning("Falling back to cached data")
                df = self._load_csv()
                if df is not None and not df.empty:
                    candles = self._to_candles(df)
                    candles = self._filter_dates(candles, start_date, end_date)
                    if candles:
                        logger.info("Loaded %d candles from stale cache", len(candles))
                        return candles
            raise DataCacheError(
                f"Cannot load data for {self._symbol}: download failed and no valid cache"
            ) from e

    def is_cache_valid(self) -> bool:
        """Check if cached data exists and is within TTL."""
        return self._is_cache_valid()

    def get_cache_age_hours(self) -> float | None:
        """Return age of cache in hours, or None if no cache."""
        if not self._csv_path.exists():
            return None
        mtime = os.path.getmtime(self._csv_path)
        return (time.time() - mtime) / 3600.0

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _is_cache_valid(self) -> bool:
        if not self._csv_path.exists():
            return False
        mtime = os.path.getmtime(self._csv_path)
        age = time.time() - mtime
        return age < self._ttl_seconds

    def _download(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
    ) -> pd.DataFrame:
        """Download data from yfinance."""
        import yfinance as yf

        ticker = _SYMBOL_MAP.get(self._symbol, self._symbol)
        logger.info(
            "Downloading %s from yfinance: %s to %s",
            ticker, start_date, end_date,
        )

        df = yf.download(
            ticker,
            start=start_date.strftime("%Y-%m-%d"),
            end=(end_date + datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=True,
            actions=False,
        )

        if df.empty:
            raise DataCacheError(f"yfinance returned empty data for {ticker}")

        # Flatten MultiIndex columns if present
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        # Overlay volume from proxy ETF if primary has zero volume
        df = self._overlay_volume(df, ticker)

        # Normalize column names
        df.columns = [c.lower() for c in df.columns]

        # Ensure required columns
        missing = _REQUIRED_COLUMNS - set(df.columns)
        if missing:
            raise DataCacheError(f"Missing columns: {missing}")

        # Reset index to get date as column
        df = df.reset_index()

        # Rename date column to timestamp
        date_col = [c for c in df.columns if c in ("date", "datetime", "timestamp")]
        if date_col:
            df = df.rename(columns={date_col[0]: "timestamp"})

        # Validate
        df = self._validate_df(df)

        return df

    def _overlay_volume(self, df: pd.DataFrame, ticker: str) -> pd.DataFrame:
        """Overlay volume from proxy ETF when primary has zero volume."""
        proxy = _VOLUME_PROXY.get(ticker)
        if proxy is None:
            return df

        # Check if primary volume is all zeros
        vol_col = "Volume" if "Volume" in df.columns else "volume"
        if vol_col not in df.columns:
            return df

        if (df[vol_col] == 0).all() or df[vol_col].isna().all():
            try:
                import yfinance as yf
                proxy_df = yf.download(
                    proxy,
                    start=df.index[0].strftime("%Y-%m-%d") if hasattr(df.index[0], "strftime") else str(df.index[0]),
                    end=df.index[-1].strftime("%Y-%m-%d") if hasattr(df.index[-1], "strftime") else str(df.index[-1]),
                    auto_adjust=True,
                    actions=False,
                )
                if not proxy_df.empty:
                    if isinstance(proxy_df.columns, pd.MultiIndex):
                        proxy_df.columns = proxy_df.columns.get_level_values(0)
                    proxy_vol = proxy_df[vol_col] if vol_col in proxy_df.columns else proxy_df.iloc[:, 0]
                    # Align by date index
                    aligned = proxy_vol.reindex(df.index, method="ffill")
                    df[vol_col] = aligned.fillna(0)
                    logger.info("Overlaid volume from %s proxy", proxy)
            except Exception as e:
                logger.warning("Failed to overlay volume from %s: %s", proxy, e)

        return df

    def _save_csv(self, df: pd.DataFrame) -> None:
        self._csv_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(self._csv_path, index=False, encoding="utf-8")
        logger.info("Saved data to %s (%d rows)", self._csv_path, len(df))

    def _load_csv(self) -> pd.DataFrame | None:
        try:
            df = pd.read_csv(self._csv_path, encoding="utf-8")
            return df
        except Exception as e:
            logger.warning("Failed to load CSV %s: %s", self._csv_path, e)
            return None

    def _validate_df(self, df: pd.DataFrame) -> pd.DataFrame:
        """Validate and clean DataFrame."""
        # Remove duplicates
        before = len(df)
        df = df.drop_duplicates(subset=["timestamp"] if "timestamp" in df.columns else None)
        if len(df) < before:
            logger.warning("Removed %d duplicate rows", before - len(df))

        # Sort by timestamp
        ts_col = "timestamp" if "timestamp" in df.columns else df.columns[0]
        df = df.sort_values(ts_col).reset_index(drop=True)

        # Drop rows with missing OHLC
        for col in ("open", "high", "low", "close"):
            if col in df.columns:
                df = df.dropna(subset=[col])

        # Ensure volume is numeric
        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)

        return df

    def _to_candles(self, df: pd.DataFrame) -> list[Candle]:
        """Convert DataFrame to Candle objects."""
        ts_col = "timestamp" if "timestamp" in df.columns else df.columns[0]
        candles: list[Candle] = []

        for _, row in df.iterrows():
            try:
                ts_val = row[ts_col]
                if isinstance(ts_val, str):
                    ts = pd.Timestamp(ts_val).to_pydatetime()
                elif isinstance(ts_val, pd.Timestamp):
                    ts = ts_val.to_pydatetime()
                else:
                    ts = pd.Timestamp(str(ts_val)).to_pydatetime()

                if ts.tzinfo is not None:
                    ts = ts.replace(tzinfo=None)

                candle = Candle(
                    instrument=self._symbol,
                    interval=TimeFrame.D1,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(row.get("volume", 0)),
                    timestamp=ts,
                    is_complete=True,
                )
                candles.append(candle)
            except Exception:
                continue

        return candles

    def _filter_dates(
        self,
        candles: list[Candle],
        start_date: datetime.date,
        end_date: datetime.date,
    ) -> list[Candle]:
        return [
            c for c in candles
            if start_date <= c.timestamp.date() <= end_date
        ]


class VixDataCache:
    """Download and cache historical India VIX data.

    Mirrors :class:`NiftyDataCache` but targets the ``^INDIAVIX``
    Yahoo Finance ticker.  VIX data is index-level (no per-instrument
    volume proxy), so the volume-overlay step is skipped.
    """

    _DEFAULT_CSV = "data/raw/indiavix_daily.csv"
    _YAHOO_TICKER = "^INDIAVIX"
    _SUPPORTED_INTERVALS = {"1d": TimeFrame.D1, "1h": TimeFrame.H1, "60m": TimeFrame.H1}

    def __init__(
        self,
        csv_path: str = _DEFAULT_CSV,
        ttl_hours: float = 24.0,
    ) -> None:
        self._csv_path = Path(csv_path)
        self._ttl_seconds = ttl_hours * 3600
        self._symbol = "INDIAVIX"

    @property
    def csv_path(self) -> Path:
        return self._csv_path

    @property
    def symbol(self) -> str:
        return self._symbol

    def load(
        self,
        start_date: datetime.date = datetime.date(2018, 1, 1),
        end_date: datetime.date | None = None,
        force_refresh: bool = False,
        interval: str = "1d",
    ) -> list[Candle]:
        """Load India VIX history, downloading if cache is stale or missing.

        Args:
            start_date: Earliest date to include.
            end_date: Latest date to include (defaults to today).
            force_refresh: If True, always download fresh data.
            interval: yfinance interval string (``"1d"``, ``"1h"``, ``"60m"``).

        Returns:
            Chronologically sorted list of Candle objects.

        Raises:
            DataCacheError: If no data can be loaded.
        """
        if end_date is None:
            end_date = datetime.date.today()

        if not force_refresh and self._is_cache_valid(interval):
            logger.info("Loading VIX data from cache: %s", self._csv_path)
            df = self._load_csv(interval)
            if df is not None and not df.empty:
                candles = self._to_candles(df, interval)
                candles = self._filter_dates(candles, start_date, end_date)
                if candles:
                    logger.info("Loaded %d VIX candles from cache", len(candles))
                    return candles
            logger.warning("VIX cache invalid or empty, attempting download")

        try:
            df = self._download(start_date, end_date, interval)
            self._save_csv(df, interval)
            candles = self._to_candles(df, interval)
            candles = self._filter_dates(candles, start_date, end_date)
            logger.info("Downloaded and cached %d VIX candles", len(candles))
            return candles
        except Exception as e:
            logger.warning("VIX download failed: %s", e)
            if self._csv_path.exists():
                logger.warning("Falling back to cached VIX data")
                df = self._load_csv(interval)
                if df is not None and not df.empty:
                    candles = self._to_candles(df, interval)
                    candles = self._filter_dates(candles, start_date, end_date)
                    if candles:
                        logger.info("Loaded %d VIX candles from stale cache", len(candles))
                        return candles
            raise DataCacheError(
                f"Cannot load VIX data: download failed and no valid cache"
            ) from e

    def is_cache_valid(self, interval: str = "1d") -> bool:
        """Check if cached VIX data exists and is within TTL."""
        return self._is_cache_valid(interval)

    def get_cache_age_hours(self, interval: str = "1d") -> float | None:
        """Return age of cache in hours, or None if no cache."""
        return None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _interval_cache_path(self, interval: str) -> Path:
        if interval == "1d":
            return self._csv_path
        return self._csv_path.with_suffix(f".{interval}.csv")

    def _is_cache_valid(self, interval: str = "1d") -> bool:
        cache_file = self._interval_cache_path(interval)
        if not cache_file.exists():
            return False
        mtime = os.path.getmtime(cache_file)
        age = time.time() - mtime
        return age < self._ttl_seconds

    def _download(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        interval: str = "1d",
    ) -> pd.DataFrame:
        import yfinance as yf

        yf_interval = interval if interval != "1h" else "60m"
        logger.info(
            "Downloading India VIX from yfinance: %s | interval=%s | %s to %s",
            self._YAHOO_TICKER, yf_interval, start_date, end_date,
        )

        df = yf.download(
            self._YAHOO_TICKER,
            start=start_date.strftime("%Y-%m-%d"),
            end=(end_date + datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
            interval=yf_interval,
            auto_adjust=True,
            actions=False,
            progress=False,
        )

        if df.empty:
            raise DataCacheError(f"yfinance returned empty data for {self._YAHOO_TICKER}")

        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        df.columns = [c.lower() for c in df.columns]

        missing = {"open", "high", "low", "close"} - set(df.columns)
        if missing:
            raise DataCacheError(f"Missing VIX columns: {missing}")

        if "volume" not in df.columns:
            df["volume"] = 0

        df = df.reset_index()

        date_col = [c for c in df.columns if c in ("date", "datetime", "timestamp")]
        if date_col:
            df = df.rename(columns={date_col[0]: "timestamp"})

        df = self._validate_df(df)
        df["interval"] = yf_interval

        return df

    def _save_csv(self, df: pd.DataFrame, interval: str) -> None:
        cache_file = self._interval_cache_path(interval)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(cache_file, index=False, encoding="utf-8")
        logger.info("Saved VIX data to %s (%d rows)", cache_file, len(df))

    def _load_csv(self, interval: str) -> pd.DataFrame | None:
        cache_file = self._interval_cache_path(interval)
        try:
            df = pd.read_csv(cache_file, encoding="utf-8")
            return df
        except Exception as e:
            logger.warning("Failed to load VIX CSV %s: %s", cache_file, e)
            return None

    def _validate_df(self, df: pd.DataFrame) -> pd.DataFrame:
        before = len(df)
        df = df.drop_duplicates(subset=["timestamp"] if "timestamp" in df.columns else None)
        if len(df) < before:
            logger.warning("Removed %d duplicate VIX rows", before - len(df))

        ts_col = "timestamp" if "timestamp" in df.columns else df.columns[0]
        df = df.sort_values(ts_col).reset_index(drop=True)

        for col in ("open", "high", "low", "close"):
            if col in df.columns:
                df = df.dropna(subset=[col])

        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)

        return df

    def _to_candles(self, df: pd.DataFrame, interval: str) -> list[Candle]:
        ts_col = "timestamp" if "timestamp" in df.columns else df.columns[0]
        tf = self._SUPPORTED_INTERVALS.get(interval, TimeFrame.D1)
        candles: list[Candle] = []

        for _, row in df.iterrows():
            try:
                ts_val = row[ts_col]
                if isinstance(ts_val, str):
                    ts = pd.Timestamp(ts_val).to_pydatetime()
                elif isinstance(ts_val, pd.Timestamp):
                    ts = ts_val.to_pydatetime()
                else:
                    ts = pd.Timestamp(str(ts_val)).to_pydatetime()

                if ts.tzinfo is not None:
                    ts = ts.replace(tzinfo=None)

                candle = Candle(
                    instrument=self._symbol,
                    interval=tf,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(row.get("volume", 0)),
                    timestamp=ts,
                    is_complete=True,
                )
                candles.append(candle)
            except Exception:
                continue

        return candles

    def _filter_dates(
        self,
        candles: list[Candle],
        start_date: datetime.date,
        end_date: datetime.date,
    ) -> list[Candle]:
        return [
            c for c in candles
            if start_date <= c.timestamp.date() <= end_date
        ]
