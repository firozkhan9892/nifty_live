"""System-wide constants for Project Alpha."""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Market timings (Indian Standard Time)
# ---------------------------------------------------------------------------
MARKET_PRE_OPEN_START: str = "09:00"
MARKET_PRE_OPEN_END: str = "09:08"
MARKET_OPEN: str = "09:15"
MARKET_CLOSE: str = "15:30"
MARKET_LUNCH_START: str = "12:00"
MARKET_LUNCH_END: str = "13:00"

# ---------------------------------------------------------------------------
# Instrument identifiers
# ---------------------------------------------------------------------------
INSTRUMENT_NIFTY: str = "NIFTY"
INSTRUMENT_BANKNIFTY: str = "BANKNIFTY"
INSTRUMENT_SENSEX: str = "SENSEX"

NSE_INDICES: list[str] = [
    INSTRUMENT_NIFTY,
    INSTRUMENT_BANKNIFTY,
]

# ---------------------------------------------------------------------------
# Contract specifications
# ---------------------------------------------------------------------------
NIFTY_LOT_SIZE: int = 50
BANKNIFTY_LOT_SIZE: int = 25

# ---------------------------------------------------------------------------
# Feature computation defaults
# ---------------------------------------------------------------------------
DEFAULT_RSI_PERIOD: int = 14
DEFAULT_ATR_PERIOD: int = 14
DEFAULT_BOLLINGER_PERIOD: int = 20
DEFAULT_BOLLINGER_STD: float = 2.0
DEFAULT_EMA_FAST: int = 12
DEFAULT_EMA_SLOW: int = 26
DEFAULT_EMA_SIGNAL: int = 9
DEFAULT_ADX_PERIOD: int = 14
DEFAULT_MACD_FAST: int = 12
DEFAULT_MACD_SLOW: int = 26
DEFAULT_MACD_SIGNAL: int = 9

# ---------------------------------------------------------------------------
# Risk defaults
# ---------------------------------------------------------------------------
DEFAULT_MAX_DAILY_LOSS_PCT: float = 3.0
DEFAULT_MAX_DRAWDOWN_PCT: float = 20.0
DEFAULT_PER_TRADE_RISK_PCT: float = 1.0
DEFAULT_MAX_POSITION_SIZE_LOTS: int = 100

# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------
SYSTEM_NAME: str = "Project Alpha"
SYSTEM_VERSION: str = "0.1.0"
