"""CSV-based market data provider for backtesting.

Loads pre-downloaded OHLCV data from CSV files and returns Candle objects.
Supports date range, symbol, and timeframe filtering.
"""

from __future__ import annotations

import csv
import datetime
from collections.abc import AsyncIterator
from pathlib import Path

from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import Candle, CandleInterval, Quote, Tick
from alpha.intelligence.market_data.provider import HistoricalCandleRequest, MarketDataProvider


class CsvMarketDataProvider(MarketDataProvider):
    """Market data provider that reads from CSV files.

    Expected CSV columns:  ``timestamp, open, high, low, close, volume``
    or                          ``date, open, high, low, close, volume``

    A ``symbol`` column is optional; if present, rows are filtered by
    the request instrument.  All timestamps are parsed as UTC.
    """

    REQUIRED_COLUMNS = {"open", "high", "low", "close", "volume"}
    TIMESTAMP_ALIASES = {"timestamp", "date", "datetime", "time"}

    def __init__(self, csv_path: Path | str) -> None:
        self._csv_path = Path(csv_path)
        self._instruments: dict[str, list[dict[str, str]]] = {}
        self._loaded = False

    async def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        if not self._csv_path.exists():
            raise ProviderConnectionError(f"CSV file not found: {self._csv_path}")
        if not self._csv_path.is_file():
            raise ProviderConnectionError(f"Not a file: {self._csv_path}")

        try:
            with open(self._csv_path, encoding="utf-8") as f:
                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    raise InvalidMarketDataError("CSV file has no header row")

                headers = {h.strip().lower() for h in reader.fieldnames}
                if not self.REQUIRED_COLUMNS.issubset(headers):
                    missing = self.REQUIRED_COLUMNS - headers
                    raise InvalidMarketDataError(
                        f"CSV missing required columns: {missing}. "
                        f"Found: {headers}"
                    )

                for row in reader:
                    cleaned = {k.strip().lower(): v.strip() for k, v in row.items() if v is not None}
                    sym = cleaned.get("symbol", "DEFAULT")
                    if sym not in self._instruments:
                        self._instruments[sym] = []
                    self._instruments[sym].append(cleaned)

            self._loaded = True
        except csv.Error as e:
            raise InvalidMarketDataError(f"CSV parse error: {e}") from e

    @staticmethod
    def _resolve_timestamp_column(headers: set[str]) -> str:
        for alias in CsvMarketDataProvider.TIMESTAMP_ALIASES:
            if alias in headers:
                return alias
        raise InvalidMarketDataError(
            f"No timestamp column found. Expected one of: {CsvMarketDataProvider.TIMESTAMP_ALIASES}"
        )

    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list[Candle]:
        await self._ensure_loaded()

        rows = self._instruments.get(request.instrument) or self._instruments.get("DEFAULT")
        if rows is None:
            raise InstrumentNotFoundError(
                f"Instrument '{request.instrument}' not found in CSV. "
                f"Available: {list(self._instruments.keys())}"
            )

        ts_col = self._resolve_timestamp_column(set(rows[0].keys()))

        candles: list[Candle] = []
        for row in rows:
            ts = self._parse_timestamp(row[ts_col])
            if ts is None:
                continue
            if not (request.from_date <= ts <= request.to_date):
                continue
            try:
                candle = Candle(
                    instrument=request.instrument,
                    interval=request.interval,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(row["volume"]),
                    timestamp=ts,
                    is_complete=True,
                )
            except (ValueError, TypeError) as e:
                raise InvalidMarketDataError(f"Failed to convert CSV row to Candle: {e}") from e
            candles.append(candle)

        candles.sort(key=lambda c: c.timestamp)
        return candles

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        await self._ensure_loaded()
        candles = await self.get_historical_candles(
            HistoricalCandleRequest(
                instrument=instrument,
                interval=CandleInterval.D1,
                from_date=datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc),
                to_date=datetime.datetime(2099, 12, 31, tzinfo=datetime.timezone.utc),
            )
        )
        if not candles:
            return None
        last = candles[-1]
        return Quote(
            instrument=instrument,
            bid_price=last.close,
            ask_price=last.close,
            bid_quantity=0,
            ask_quantity=0,
            timestamp=last.timestamp,
        )

    async def subscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> AsyncIterator[Tick]:
        """Not supported for CSV provider. Raises ``NotImplementedError``."""
        raise NotImplementedError("CsvMarketDataProvider does not support tick subscriptions")

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        """No-op for CSV provider."""

    async def health_check(self) -> bool:
        try:
            await self._ensure_loaded()
            return True
        except Exception:
            return False

    @staticmethod
    def _parse_timestamp(value: str) -> datetime.datetime | None:
        formats = [
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S.%f",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d",
            "%d-%m-%Y",
            "%d/%m/%Y",
            "%d/%m/%Y %H:%M:%S",
        ]
        for fmt in formats:
            try:
                dt = datetime.datetime.strptime(value, fmt)
                return dt.replace(tzinfo=datetime.timezone.utc)
            except ValueError:
                continue
        return None
