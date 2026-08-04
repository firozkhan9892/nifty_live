import json, os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
BASE = os.path.dirname(__file__)
JOURNAL_PATH = os.path.join(BASE, "trade_journal.json")

def _load():
    if os.path.exists(JOURNAL_PATH):
        with open(JOURNAL_PATH) as f:
            return json.load(f)
    return {"trades": []}

def analyze():
    data = _load()
    trades = data.get("trades", [])
    executed = [t for t in trades if t["status"] in ("correct", "wrong")]
    if not executed:
        return {"error": "No executed trades yet."}

    r = {}
    r["total"] = len(trades)
    r["executed"] = len(executed)
    r["pending"] = sum(1 for t in trades if t["status"] == "pending")
    r["wins"] = sum(1 for t in executed if t["status"] == "correct")
    r["losses"] = sum(1 for t in executed if t["status"] == "wrong")
    r["win_rate"] = round(r["wins"] / r["executed"] * 100, 1) if r["executed"] else 0

    pnls = [t["pnl_pct"] for t in executed if t["pnl_pct"] is not None]
    r["avg_pnl"] = round(sum(pnls) / len(pnls), 2) if pnls else 0
    r["total_pnl"] = round(sum(pnls), 2) if pnls else 0
    r["best_trade"] = round(max(pnls), 2) if pnls else 0
    r["worst_trade"] = round(min(pnls), 2) if pnls else 0

    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))
    r["profit_factor"] = round(gross_profit / gross_loss, 2) if gross_loss else float("inf")

    r["avg_rr"] = round(sum(t.get("rr_ratio", 0) for t in executed) / len(executed), 2)

    # Win rate by confidence bracket
    brackets = {"60-70": (60, 70), "70-80": (70, 80), "80-90": (80, 90), "90-100": (90, 100)}
    r["by_confidence"] = {}
    for label, (lo, hi) in brackets.items():
        group = [t for t in executed if lo <= t.get("confidence", 0) < hi]
        if group:
            w = sum(1 for t in group if t["status"] == "correct")
            r["by_confidence"][label] = {"trades": len(group), "wins": w, "win_rate": round(w / len(group) * 100, 1)}

    # Win rate by direction
    for d in ("BUY", "SELL"):
        group = [t for t in executed if t.get("direction") == d]
        if group:
            w = sum(1 for t in group if t["status"] == "correct")
            r[f"by_{d.lower()}"] = {"trades": len(group), "wins": w, "win_rate": round(w / len(group) * 100, 1)}

    # Win rate by conflict score
    for c in ("LOW", "MIXED", "HIGH"):
        group = [t for t in executed if t.get("conflict", "").upper() == c]
        if group:
            w = sum(1 for t in group if t["status"] == "correct")
            r[f"by_{c.lower()}_conflict"] = {"trades": len(group), "wins": w, "win_rate": round(w / len(group) * 100, 1)}

    # Win rate by day of week
    days_map = {}
    for t in executed:
        try:
            dt = datetime.strptime(t["date"], "%Y-%m-%d")
            day = dt.strftime("%A")
            days_map.setdefault(day, []).append(t)
        except:
            pass
    r["by_day"] = {}
    for day, group in sorted(days_map.items()):
        w = sum(1 for t in group if t["status"] == "correct")
        pnl = sum(t["pnl_pct"] for t in group if t["pnl_pct"] is not None)
        r["by_day"][day] = {"trades": len(group), "wins": w, "win_rate": round(w / len(group) * 100, 1), "pnl": round(pnl, 2)}

    # Monthly
    months = defaultdict(list)
    for t in executed:
        months[t["date"][:7]].append(t)
    r["by_month"] = {}
    for ym, group in sorted(months.items()):
        w = sum(1 for t in group if t["status"] == "correct")
        pnl = sum(t["pnl_pct"] for t in group if t["pnl_pct"] is not None)
        r["by_month"][ym] = {"trades": len(group), "wins": w, "win_rate": round(w / len(group) * 100, 1), "pnl": round(pnl, 2)}

    # Cumulative P&L
    cum = 0
    r["equity_curve"] = []
    for t in reversed(trades):
        if t["pnl_pct"] is not None:
            cum += t["pnl_pct"]
            r["equity_curve"].append({"id": t["id"], "date": t["date"], "pnl": cum})

    return r


def print_analysis(r):
    if "error" in r:
        print(f"  {r['error']}")
        return

    print(f"\n  PERFORMANCE SUMMARY")
    print(f"  {'='*55}")
    print(f"  Total Trades  : {r['total']} (Executed: {r['executed']}, Pending: {r['pending']})")
    print(f"  Win Rate      : {r['wins']}/{r['executed']} = {r['win_rate']:.1f}%")
    print(f"  Total P&L     : {r['total_pnl']:+.2f}%")
    print(f"  Avg P&L       : {r['avg_pnl']:+.2f}%")
    print(f"  Best Trade    : {r['best_trade']:+.2f}%")
    print(f"  Worst Trade   : {r['worst_trade']:+.2f}%")
    print(f"  Profit Factor : {r['profit_factor']:.2f}x")
    print(f"  Avg R:R       : {r['avg_rr']:.2f}")

    print(f"\n  BY CONFIDENCE BRACKET")
    print(f"  {'='*55}")
    for bracket in ("60-70", "70-80", "80-90", "90-100"):
        if bracket in r.get("by_confidence", {}):
            b = r["by_confidence"][bracket]
            print(f"  {bracket:<10} {b['trades']:>3} trades | Wins: {b['wins']:>2} | WR: {b['win_rate']:>5.1f}%")

    print(f"\n  BY SIGNAL DIRECTION")
    print(f"  {'='*55}")
    for d in ("BUY", "SELL"):
        key = f"by_{d.lower()}"
        if key in r:
            print(f"  {d:<6} {r[key]['trades']:>3} trades | Wins: {r[key]['wins']:>2} | WR: {r[key]['win_rate']:>5.1f}%")

    print(f"\n  BY CONFLICT SCORE")
    print(f"  {'='*55}")
    for c in ("LOW", "MIXED", "HIGH"):
        key = f"by_{c.lower()}_conflict"
        if key in r:
            print(f"  {c:<6} {r[key]['trades']:>3} trades | Wins: {r[key]['wins']:>2} | WR: {r[key]['win_rate']:>5.1f}%")

    print(f"\n  BY DAY OF WEEK")
    print(f"  {'='*55}")
    for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday"):
        if day in r.get("by_day", {}):
            d = r["by_day"][day]
            print(f"  {day:<10} {d['trades']:>3} trades | WR: {d['win_rate']:>5.1f}% | P&L: {d['pnl']:+.2f}%")

    print(f"\n  MONTHLY PERFORMANCE")
    print(f"  {'='*55}")
    for ym, d in r.get("by_month", {}).items():
        print(f"  {ym:<8} {d['trades']:>3} trades | WR: {d['win_rate']:>5.1f}% | P&L: {d['pnl']:+.2f}%")


def export_csv(path=None):
    data = _load()
    trades = data.get("trades", [])
    if not trades:
        print("  No trades to export.")
        return
    if path is None:
        path = os.path.join(BASE, "trades_export.csv")
    with open(path, "w") as f:
        f.write("id,date,time,direction,entry,sl,target,exit_price,pnl_pct,rr_ratio,confidence,conflict,obv,vol_status,status,mfe,mae\n")
        for t in trades:
            f.write(f"{t['id']},{t.get('date','')},{t.get('time','')},{t.get('direction','')},{t.get('entry','')},{t.get('sl','')},{t.get('target','')},{t.get('exit_price','') or ''},{t.get('pnl_pct','') or ''},{t.get('rr_ratio','')},{t.get('confidence','')},{t.get('conflict','')},{t.get('obv','')},{t.get('vol_status','')},{t.get('status','')},{t.get('mfe','') or ''},{t.get('mae','') or ''}\n")
    print(f"  Exported {len(trades)} trades → {path}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "csv":
        export_csv()
    else:
        r = analyze()
        print_analysis(r)
