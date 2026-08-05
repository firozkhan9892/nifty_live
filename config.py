import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    TELEGRAM_CHAT_ID = int(os.getenv("TELEGRAM_CHAT_ID", "0"))

    ANGEL_CLIENT_ID = os.getenv("ANGEL_CLIENT_ID")
    ANGEL_API_KEY = os.getenv("ANGEL_API_KEY")
    ANGEL_SECRET_KEY = os.getenv("ANGEL_SECRET_KEY")
    ANGEL_PASSWORD = os.getenv("ANGEL_PASSWORD")
    ANGEL_TOTP_SECRET = os.getenv("ANGEL_TOTP_SECRET")

    MODEL_PATH = "model.pkl"
    ACCURACY_DB = "accuracy.json"
    NIFTY_SYMBOL = "NIFTY"
    EXCHANGE = "NSE"
    INTERVAL = "FIFTEEN_MINUTE"
    TRAIN_PERIOD_DAYS = 120
    HISTORICAL_CANDLES = 100
    NIFTY_YAHOO = "^NSEI"
    TELEGRAM_PROXY = os.getenv("TELEGRAM_PROXY") or os.getenv("HTTP_PROXY")
    LSTM_MODEL_PATH = "model_lstm.keras"
    XGB_WEIGHT = float(os.getenv("XGB_WEIGHT", "0.35"))
    LSTM_TRAIN_ATTEMPTS = int(os.getenv("LSTM_TRAIN_ATTEMPTS", "12"))
    XGB_TUNE = os.getenv("XGB_TUNE", "false").lower() == "true"

    WA_TOKEN = os.getenv("WA_TOKEN")
    WA_PHONE_ID = os.getenv("WA_PHONE_ID")
    WA_TO = os.getenv("WA_TO")

    MAX_DAILY_TRADES = int(os.getenv("MAX_DAILY_TRADES", "3"))
    DAILY_LOSS_LIMIT = float(os.getenv("DAILY_LOSS_LIMIT", "-1.5"))
    DAILY_PROFIT_TARGET = float(os.getenv("DAILY_PROFIT_TARGET", "3.0"))
    EMERGENCY_KILL = os.getenv("EMERGENCY_KILL", "false").lower() == "true"

    # --- Risk Management Layer ---
    # Dynamic position sizing
    ATR_POSITION_SCALE_ENABLED = os.getenv("ATR_POSITION_SCALE_ENABLED", "true").lower() == "true"
    ATR_VOLATILITY_THRESHOLD = float(os.getenv("ATR_VOLATILITY_THRESHOLD", "1.5"))  # ATR% above this → scale down
    ATR_BASE_SIZE_PCT = float(os.getenv("ATR_BASE_SIZE_PCT", "100"))  # base position size %

    # Kelly Criterion
    KELLY_ENABLED = os.getenv("KELLY_ENABLED", "true").lower() == "true"
    KELLY_MAX_FRACTION = float(os.getenv("KELLY_MAX_FRACTION", "0.5"))  # cap Kelly at 50%
    KELLY_WIN_RATE = float(os.getenv("KELLY_WIN_RATE", "0"))  # 0 = auto from journal
    KELLY_AVG_WIN = float(os.getenv("KELLY_AVG_WIN", "0"))
    KELLY_AVG_LOSS = float(os.getenv("KELLY_AVG_LOSS", "0"))

    # Portfolio-level limits
    MAX_DAILY_LOSS_PCT = float(os.getenv("MAX_DAILY_LOSS_PCT", "2.0"))  # -2% blocks new trades
    MAX_CONCURRENT_TRADES = int(os.getenv("MAX_CONCURRENT_TRADES", "1"))
    MAX_CONSECUTIVE_LOSSES = int(os.getenv("MAX_CONSECUTIVE_LOSSES", "3"))
    CONS_LOSS_ACTION = os.getenv("CONS_LOSS_ACTION", "halve_position")  # or "pause_day"

    # Circuit breakers
    VOLATILITY_CIRCUIT_ENABLED = os.getenv("VOLATILITY_CIRCUIT_ENABLED", "true").lower() == "true"
    VOLATILITY_CIRCUIT_MULTIPLE = float(os.getenv("VOLATILITY_CIRCUIT_MULTIPLE", "2.5"))  # skip if ATR > 2.5x avg
    CONF_STABILITY_ENABLED = os.getenv("CONF_STABILITY_ENABLED", "true").lower() == "true"
    CONF_STABILITY_MAX_SWING = float(os.getenv("CONF_STABILITY_MAX_SWING", "15"))  # points swing = glitch flag

    RR_MINIMUM = float(os.getenv("RR_MINIMUM", "1.5"))
    CONF_LOW_THRESHOLD = 70
    CONF_HIGH_THRESHOLD = 85

    # --- Smart bucket-based threshold (data-driven TRADE gate) ---
    SMART_TRADE_ENABLED = os.getenv("SMART_TRADE_ENABLED", "true").lower() == "true"
    SMART_MIN_N = int(os.getenv("SMART_MIN_N", "10"))        # min closed samples in a confidence bucket
    SMART_EDGE = float(os.getenv("SMART_EDGE", "0.55"))      # Wilson lower-bound win-rate to treat bucket as tradeable
    SMART_CONF_FLOOR = float(os.getenv("SMART_CONF_FLOOR", "65"))  # never TRADE below this confidence
    BASE_WATCH_CONF = float(os.getenv("BASE_WATCH_CONF", "65"))
    BASE_TRADE_CONF = float(os.getenv("BASE_TRADE_CONF", "85"))
    PENALTY_OBV_MISMATCH = float(os.getenv("PENALTY_OBV_MISMATCH", "5"))
    PENALTY_CONFLICT_TREND = float(os.getenv("PENALTY_CONFLICT_TREND", "7"))
    PENALTY_LOW_VOLUME = float(os.getenv("PENALTY_LOW_VOLUME", "5"))
    REGIME_SL_MAP = {"trending_up": 2.0, "trending_down": 2.0, "sideways": 1.5, "volatile": 2.5}
    REGIME_TP_MAP = {"trending_up": 4.0, "trending_down": 4.0, "sideways": 2.5, "volatile": 3.0}
    ATR_SL_MAX_LOW_CONF = 1.8
    ATR_TP_MAX_LOW_CONF = 3.0
    ATR_SL_MIN_HIGH_CONF = 2.5
    ATR_TP_MIN_HIGH_CONF = 4.5
    MAX_HOLD_BARS = int(os.getenv("MAX_HOLD_BARS", "26"))
    SLIPPAGE_PCT = float(os.getenv("SLIPPAGE_PCT", "0.03"))
    BROKERAGE_PER_TRADE = float(os.getenv("BROKERAGE_PER_TRADE", "20"))
    STT_SELL_PCT = float(os.getenv("STT_SELL_PCT", "0.025"))
    EXCHANGE_CHARGE_PCT = float(os.getenv("EXCHANGE_CHARGE_PCT", "0.00345"))
    GST_PCT = float(os.getenv("GST_PCT", "18"))
    SEBI_CHARGE_PER_CRORE = float(os.getenv("SEBI_CHARGE_PER_CRORE", "10"))
    HOLDOUT_DAYS = int(os.getenv("HOLDOUT_DAYS", "30"))
    WF_TRAIN_MONTHS = int(os.getenv("WF_TRAIN_MONTHS", "3"))
    WF_TEST_MONTHS = int(os.getenv("WF_TEST_MONTHS", "1"))
