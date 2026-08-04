"""Compare risk layer enabled vs disabled on historical paper trades.

Reads the deduplicated journal, replays trades sequentially,
and applies risk rules to show impact on trade count, P&L, and drawdown.
"""
import os, sys, json
import numpy as np
from datetime import datetime, timezone, timedelta

BASE = os.path.dirname(__file__)
JOURNAL_PATH = os.path.join(BASE, "trade_journal.json")
IST = timezone(timedelta(hours=5, minutes=30))


def load_trades():
    with open(JOURNAL_PATH) as f:
        data = json.load(f)
    trades = [t for t in data["trades"]
              if t["status"] in ("correct", "wrong") and t.get("pnl_pct") is not None]
    trades.sort(key=lambda t: t.get("date", "") + t.get("time", ""))
    return trades


def simulate_no_risk(trades):
    """Baseline: take every trade as-is."""
    pnl = [t["pnl_pct"] for t in trades]
    cumsum = np.cumsum(pnl)
    peak = np.maximum.accumulate(cumsum)
    dd = peak - cumsum
    return {
        "trades": len(trades),
        "pnl_total": round(sum(pnl), 2),
        "max_dd": round(max(dd) if len(dd) > 0 else 0, 2),
        "wins": sum(1 for t in trades if t["status"] == "correct"),
        "losses": sum(1 for t in trades if t["status"] == "wrong"),
    }


def simulate_with_risk(trades, max_daily_loss_pct=2.0, max_concurrent=1,
                       max_consecutive=3, cons_loss_action="halve_position",
                       max_daily_trades=3):
    """Apply risk rules chronologically."""
    taken = []
    daily_pnl = {}
    daily_trade_count = {}
    consecutive_losses = 0
    halved = False

    for t in trades:
        date = t.get("date", "unknown")
        pnl = t["pnl_pct"]

        # Initialize daily tracking
        if date not in daily_pnl:
            daily_pnl[date] = 0.0
            daily_trade_count[date] = 0

        # Check daily loss limit (using cumulative closed P&L)
        if daily_pnl[date] <= -max_daily_loss_pct:
            continue  # block

        # Check max daily trades
        if daily_trade_count[date] >= max_daily_trades:
            continue

        # Check concurrent (already resolved, but enforce max_per_day limit)
        # For backtest simulation, we just count closed trades per day

        # Check consecutive losses
        pos_size = 1.0
        if consecutive_losses >= max_consecutive:
            if cons_loss_action == "pause_day":
                continue  # skip the rest of the day
            elif cons_loss_action == "halve_position":
                pos_size = 0.5

        taken.append({
            "date": date,
            "direction": t["direction"],
            "pnl_pct": pnl * pos_size,
            "status": t["status"],
            "pos_size": pos_size,
        })

        daily_trade_count[date] += 1

        # Update daily P&L and consecutive loss counter
        if pnl > 0:
            consecutive_losses = 0
            halved = False
        else:
            consecutive_losses += 1

        daily_pnl[date] += pnl * pos_size

    pnl = [tr["pnl_pct"] for tr in taken]
    cumsum = np.cumsum(pnl) if pnl else np.array([0.0])
    peak = np.maximum.accumulate(cumsum)
    dd = peak - cumsum
    return {
        "trades": len(taken),
        "pnl_total": round(sum(pnl), 2),
        "max_dd": round(max(dd) if len(dd) > 0 else 0, 2),
        "wins": sum(1 for tr in taken if tr["status"] == "correct"),
        "losses": sum(1 for tr in taken if tr["status"] == "wrong"),
        "blocked": len(trades) - len(taken),
        "blocked_pct": round((len(trades) - len(taken)) / len(trades) * 100, 1) if trades else 0,
    }


def main():
    trades = load_trades()
    if not trades:
        print("  No closed trades found in journal")
        return

    print(f"\n  === Risk Layer Comparison ({len(trades)} paper trades) ===\n")

    base = simulate_no_risk(trades)
    print(f"  {'No Risk (Baseline)':<30} {'With Risk':<30}")
    print(f"  {'-'*30} {'-'*30}")
    print(f"  Trades:    {base['trades']:<28} Trades:    ?")
    print(f"  Wins:      {base['wins']:<28} Wins:      ?")
    print(f"  Losses:    {base['losses']:<28} Losses:    ?")
    print(f"  Net P&L:   {base['pnl_total']:+.2f}%{'':26} Net P&L:   ?")
    print(f"  Max DD:    {base['max_dd']:.2f}%{'':28} Max DD:    ?")
    print()

    # Test various risk configurations
    configs = [
        ("Default (loss 2%, consec 3, halve)", 2.0, 1, 3, "halve_position", 3),
        ("Conservative (loss 1%, consec 2, pause)", 1.0, 1, 2, "pause_day", 2),
        ("Aggressive (loss 3%, consec 5)", 3.0, 1, 5, "halve_position", 5),
    ]

    for label, dl, mc, ml, action, mdt in configs:
        result = simulate_with_risk(trades, dl, mc, ml, action, mdt)
        print(f"  --- {label} ---")
        print(f"  Trades: {result['trades']} ({result['blocked']} blocked, -{result['blocked_pct']}%)")
        print(f"  Wins: {result['wins']} | Losses: {result['losses']}")
        print(f"  Net P&L: {result['pnl_total']:+.2f}% (baseline: {base['pnl_total']:+.2f}%)")
        print(f"  Max DD:  {result['max_dd']:.2f}% (baseline: {base['max_dd']:.2f}%)")
        print()

    # Per-trade detail for default config
    print(f"  --- Per-trade impact (Default config) ---")
    default_risk = simulate_with_risk(trades)
    base_cum = np.cumsum([t["pnl_pct"] for t in trades])
    risk_pnl = []
    for t in trades:
        date = t.get("date", "")
        pnl = t["pnl_pct"]
        risk_pnl.append(pnl)

    # Only show trades where risk changed the outcome
    blocked_entries = []
    daily_pnl = {}
    consecutive_losses = 0
    for t in trades:
        date = t.get("date", "unknown")
        if date not in daily_pnl:
            daily_pnl[date] = 0.0
        if daily_pnl[date] <= -2.0:
            blocked_entries.append(t)
            continue
        if consecutive_losses >= 3:
            blocked_entries.append(t)
            continue
        if t["pnl_pct"] > 0:
            consecutive_losses = 0
        else:
            consecutive_losses += 1
        daily_pnl[date] += t["pnl_pct"]

    if blocked_entries:
        print(f"  {len(blocked_entries)} trades would be blocked:")
        for bt in blocked_entries[:10]:
            print(f"    {bt['date']} {bt['direction']} pnl={bt['pnl_pct']:+.2f}%")
        if len(blocked_entries) > 10:
            print(f"    ... and {len(blocked_entries)-10} more")
    else:
        print(f"  No trades blocked by risk layer with default config")

    print()


if __name__ == "__main__":
    main()
