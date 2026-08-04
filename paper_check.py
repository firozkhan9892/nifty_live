"""EOD Paper Trading Check - Run after market close to verify pending trades."""
import os, sys, json, logging
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(__file__))
logging.basicConfig(level=logging.ERROR)

IST = timezone(timedelta(hours=5, minutes=30))
JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "trade_journal.json")

def load_journal():
    if os.path.exists(JOURNAL_PATH):
        with open(JOURNAL_PATH) as f:
            return json.load(f)
    return {"total": 0, "correct": 0, "wrong": 0, "pending": 0, "trades": []}

def save_journal(data):
    with open(JOURNAL_PATH, "w") as f:
        json.dump(data, f, indent=2)

def get_todays_high_low():
    """Fetch today's 1min data from Angel One or yfinance to get high/low."""
    try:
        from config import Config
        from angel import AngelClient
        config = Config()
        angel = AngelClient(config)
        angel.login()
        df = angel.get_nifty_candles(375)  # ~6.25 hrs of 1min data
        if df is not None and len(df) > 10:
            today = datetime.now(IST).strftime("%Y-%m-%d")
            df = df[df["timestamp"].dt.strftime("%Y-%m-%d") == today]
            if len(df) > 0:
                high = float(df["high"].max())
                low = float(df["low"].min())
                close = float(df["close"].iloc[-1])
                return high, low, close, len(df)
    except:
        pass
    try:
        import yfinance as yf
        df = yf.download("^NSEI", period="1d", interval="1m", progress=False)
        if not df.empty:
            high = float(df["High"].max())
            low = float(df["Low"].min())
            close = float(df["Close"].iloc[-1])
            return high, low, close, len(df)
    except:
        pass
    return None, None, None, 0

def check_pending(data, high, low):
    today = datetime.now(IST).strftime("%Y-%m-%d")
    updated = []
    for t in data["trades"]:
        if t["status"] != "pending":
            continue
        trade_date = t.get("date", t["time"][:10])
        if trade_date != today:
            continue
        is_buy = t["direction"] == "BUY"
        if is_buy:
            if high >= t["target"]:
                t["status"] = "correct"
                t["target_hit"] = True
                t["exit_price"] = round(t["target"], 2)
                t["pnl_pct"] = round((t["target"] - t["entry"]) / t["entry"] * 100, 2)
                updated.append(t["id"])
            elif low <= t["sl"]:
                t["status"] = "wrong"
                t["sl_hit"] = True
                t["exit_price"] = round(t["sl"], 2)
                t["pnl_pct"] = round((t["sl"] - t["entry"]) / t["entry"] * 100, 2)
                updated.append(t["id"])
            else:
                t["status"] = "wrong"
                t["exit_price"] = round(close, 2)
                t["pnl_pct"] = round((close - t["entry"]) / t["entry"] * 100, 2)
                updated.append(t["id"])
        else:
            if low <= t["target"]:
                t["status"] = "correct"
                t["target_hit"] = True
                t["exit_price"] = round(t["target"], 2)
                t["pnl_pct"] = round((t["entry"] - t["target"]) / t["entry"] * 100, 2)
                updated.append(t["id"])
            elif high >= t["sl"]:
                t["status"] = "wrong"
                t["sl_hit"] = True
                t["exit_price"] = round(t["sl"], 2)
                t["pnl_pct"] = round((t["entry"] - t["sl"]) / t["entry"] * 100, 2)
                updated.append(t["id"])
            else:
                t["status"] = "correct" if close < t["entry"] else "wrong"
                t["exit_price"] = round(close, 2)
                t["pnl_pct"] = round((t["entry"] - close) / t["entry"] * 100, 2)
                updated.append(t["id"])
    if updated:
        data["correct"] = sum(1 for t in data["trades"] if t["status"] == "correct")
        data["wrong"] = sum(1 for t in data["trades"] if t["status"] == "wrong")
        data["pending"] = sum(1 for t in data["trades"] if t["status"] == "pending")
        save_journal(data)
    return updated

if __name__ == "__main__":
    print(f"Running EOD paper check at {datetime.now(IST).strftime('%I:%M %p')} IST")
    data = load_journal()
    pending = [t for t in data["trades"] if t["status"] == "pending"]
    if not pending:
        print("No pending trades to check.")
    else:
        print(f"Found {len(pending)} pending trades. Fetching today's high/low...")
        high, low, close, bars = get_todays_high_low()
        if high is None:
            print("Could not fetch market data. Try again after market close.")
        else:
            print(f"Today's High: {high:.2f}, Low: {low:.2f}, Close: {close:.2f} ({bars} bars)")
            updated = check_pending(data, high, low)
            if updated:
                print(f"Updated {len(updated)} trades: {updated}")
            else:
                print("No trades matched SL/target today.")
    from journal import print_journal
    print()
    print_journal()
