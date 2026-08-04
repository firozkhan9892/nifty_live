import os, json, logging, time
from datetime import datetime, timezone, timedelta
from collections import defaultdict

logging.basicConfig(level=logging.ERROR)
IST = timezone(timedelta(hours=5, minutes=30))
JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "trade_journal.json")

POSITIONS_PATH = os.path.join(os.path.dirname(__file__), "positions.json")

def _load_positions():
    if os.path.exists(POSITIONS_PATH):
        try:
            with open(POSITIONS_PATH) as f:
                return json.load(f)
        except Exception:
            pass
    return {"open": [], "closed": [], "day_pnl": 0, "total_pnl": 0, "today": ""}

def _save_positions(data):
    tmp = POSITIONS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    import shutil
    shutil.move(tmp, POSITIONS_PATH)

class PaperTrader:
    def __init__(self, initial_capital=100000):
        self.capital = initial_capital
        self.positions = _load_positions()
        self._check_day_reset()

    def _check_day_reset(self):
        today = datetime.now(IST).strftime("%Y-%m-%d")
        if self.positions.get("today") != today:
            self.positions["day_pnl"] = 0
            self.positions["today"] = today
            _save_positions(self.positions)

    def get_position(self, symbol="NIFTY"):
        for p in self.positions["open"]:
            if p["symbol"] == symbol:
                return p
        return None

    def has_open_position(self, symbol="NIFTY"):
        return self.get_position(symbol) is not None

    def open_trade(self, signal, entry, sl, target, confidence, symbol="NIFTY",
                   regime=None, tf_alignment=None, strategy=None, reason=""):
        if self.has_open_position(symbol):
            return {"error": f"Position already open for {symbol}"}
        now = datetime.now(IST)
        position = {
            "id": len(self.positions["open"]) + len(self.positions["closed"]) + 1,
            "symbol": symbol,
            "direction": signal,
            "entry": entry,
            "sl": sl,
            "target": target,
            "confidence": confidence,
            "regime": regime,
            "tf_alignment": tf_alignment,
            "strategy": strategy,
            "reason": reason,
            "open_time": now.strftime("%Y-%m-%d %I:%M %p"),
            "open_date": now.strftime("%Y-%m-%d"),
            "size": 1,
            "status": "open",
            "exit_price": None,
            "pnl_pct": None,
            "pnl_rupees": None,
        }
        self.positions["open"].append(position)
        _save_positions(self.positions)
        return {"success": True, "position": position}

    def close_trade(self, current_price, symbol="NIFTY", reason="manual"):
        position = self.get_position(symbol)
        if not position:
            return {"error": f"No open position for {symbol}"}
        is_buy = position["direction"] == "BUY"
        pnl_pct = (current_price - position["entry"]) / position["entry"] * 100 if is_buy else (position["entry"] - current_price) / position["entry"] * 100
        pnl_rupees = round(self.capital * pnl_pct / 100, 2)
        now = datetime.now(IST)
        position["exit_price"] = round(current_price, 2)
        position["pnl_pct"] = round(pnl_pct, 2)
        position["pnl_rupees"] = pnl_rupees
        position["close_time"] = now.strftime("%Y-%m-%d %I:%M %p")
        position["close_reason"] = reason
        position["status"] = "closed"
        self.positions["open"] = [p for p in self.positions["open"] if p["id"] != position["id"]]
        self.positions["closed"].append(position)
        self.positions["day_pnl"] = round(self.positions["day_pnl"] + pnl_pct, 2)
        self.positions["total_pnl"] = round(self.positions["total_pnl"] + pnl_pct, 2)
        self.capital += pnl_rupees
        _save_positions(self.positions)
        return {"success": True, "position": position}

    def check_positions(self, high, low):
        results = []
        for p in list(self.positions["open"]):
            is_buy = p["direction"] == "BUY"
            if is_buy:
                if high >= p["target"]:
                    r = self.close_trade(p["target"], p["symbol"], "target_hit")
                    r["display"] = "TARGET HIT"
                    results.append(r)
                elif low <= p["sl"]:
                    r = self.close_trade(p["sl"], p["symbol"], "stop_loss")
                    r["display"] = "SL HIT"
                    results.append(r)
            else:
                if low <= p["target"]:
                    r = self.close_trade(p["target"], p["symbol"], "target_hit")
                    r["display"] = "TARGET HIT"
                    results.append(r)
                elif high >= p["sl"]:
                    r = self.close_trade(p["sl"], p["symbol"], "stop_loss")
                    r["display"] = "SL HIT"
                    results.append(r)
        return results

    def daily_summary(self):
        self._check_day_reset()
        today = datetime.now(IST).strftime("%Y-%m-%d")
        today_trades = [t for t in self.positions["closed"] if t.get("open_date") == today]
        wins = sum(1 for t in today_trades if t.get("pnl_pct", 0) > 0)
        losses = sum(1 for t in today_trades if t.get("pnl_pct", 0) < 0)
        return {
            "day": today,
            "open_positions": len(self.positions["open"]),
            "closed_today": len(today_trades),
            "wins": wins,
            "losses": losses,
            "day_pnl": round(self.positions["day_pnl"], 2),
            "total_pnl": round(self.positions["total_pnl"], 2),
            "capital": round(self.capital, 2),
        }

    def all_positions(self):
        open_positions = []
        for p in self.positions["open"]:
            now_price = p.get("entry", 0)
            is_buy = p["direction"] == "BUY"
            current_pnl = (now_price - p["entry"]) / p["entry"] * 100 if is_buy else (p["entry"] - now_price) / p["entry"] * 100
            open_positions.append({
                **p,
                "current_pnl": round(current_pnl, 2),
            })
        return {"open": open_positions, "closed": self.positions["closed"][-50:]}

if __name__ == "__main__":
    pt = PaperTrader()
    while True:
        print("\n1. View Positions  2. Daily Summary  3. Exit")
        c = input("Choice: ").strip()
        if c == "1":
            pos = pt.all_positions()
            for p in pos["open"]:
                print(f"  OPEN: {p['direction']} @ {p['entry']} | SL: {p['sl']} | Target: {p['target']} | PnL: {p.get('current_pnl',0):+.2f}%")
            for p in pos["closed"][-5:]:
                lbl = "WIN" if p.get("pnl_pct",0) > 0 else "LOSS"
                print(f"  {lbl}: {p['direction']} @ {p['entry']} | PnL: {p['pnl_pct']:+.2f}% | {p.get('close_reason','')}")
        elif c == "2":
            s = pt.daily_summary()
            print(f"  Day: {s['day']} | Open: {s['open_positions']} | Closed: {s['closed_today']}")
            print(f"  Wins: {s['wins']} | Losses: {s['losses']} | Day PnL: {s['day_pnl']:+.2f}%")
