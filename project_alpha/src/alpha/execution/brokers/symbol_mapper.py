from __future__ import annotations

import abc
import csv
from pathlib import Path


class SymbolMapper(abc.ABC):
    @abc.abstractmethod
    def get_token(self, symbol: str, exchange: str = "NSE") -> str | None:
        ...

    @abc.abstractmethod
    def get_symbol(self, token: str, exchange: str = "NSE") -> str | None:
        ...

    @abc.abstractmethod
    def is_equity(self, symbol: str) -> bool:
        ...


class AngelOneSymbolMapper(SymbolMapper):
    """Maps Indian instrument symbols to Angel One tokens.

    Loads symbol-to-token mappings from a local CSV file with columns:
        symbol,token,exchange,lot_size,tick_size

    Falls back to NSE if no exchange is specified.
    """

    def __init__(self, csv_path: str | None = None) -> None:
        self._token_map: dict[str, dict[str, str]] = {}
        self._symbol_map: dict[str, dict[str, str]] = {}
        self._equity_map: dict[str, bool] = {}
        self._loaded = False

        if csv_path is not None:
            self.load(csv_path)

    def load(self, csv_path: str) -> None:
        path = Path(csv_path)
        if not path.exists():
            raise FileNotFoundError(f"Symbol mapping CSV not found: {csv_path}")

        with open(path, newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                symbol = row["symbol"].strip()
                token = row["token"].strip()
                exchange = row.get("exchange", "NSE").strip().upper()
                self._token_map.setdefault(exchange, {})[symbol] = token
                self._symbol_map.setdefault(exchange, {})[token] = symbol
                self._equity_map[symbol] = row.get("instrument_type", "").strip().upper() == "EQ"
        self._loaded = True

    def get_token(self, symbol: str, exchange: str = "NSE") -> str | None:
        exchange = exchange.upper()
        return self._token_map.get(exchange, {}).get(symbol.upper())

    def get_symbol(self, token: str, exchange: str = "NSE") -> str | None:
        exchange = exchange.upper()
        return self._symbol_map.get(exchange, {}).get(token)

    def is_equity(self, symbol: str) -> bool:
        return self._equity_map.get(symbol.upper(), False)

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def add_mapping(self, symbol: str, token: str, exchange: str = "NSE", is_equity: bool = False) -> None:
        exchange = exchange.upper()
        self._token_map.setdefault(exchange, {})[symbol.upper()] = token
        self._symbol_map.setdefault(exchange, {})[token] = symbol.upper()
        self._equity_map[symbol.upper()] = is_equity
        self._loaded = True

    def clear(self) -> None:
        self._token_map.clear()
        self._symbol_map.clear()
        self._equity_map.clear()
        self._loaded = False
