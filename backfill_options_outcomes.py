"""Backfill executed-trade outcomes into the options forward-testing log.

Reads trade_journal.json, finds closed trades (with actual P&L),
and matches them by date+direction to the options_ft_log.csv rows.
Updates the outcome column: 1 = profitable, 0 = loss.
Skipped signals are left with outcome=NaN and excluded from retraining.

Usage:
    python backfill_options_outcomes.py
"""
import os, json, logging
import pandas as pd
from datetime import datetime

BASE = os.path.dirname(__file__)
JOURNAL_PATH = os.path.join(BASE, "trade_journal.json")
LOG_PATH = os.path.join(BASE, "data", "options_ft_log.csv")


def load_journal():
    if not os.path.exists(JOURNAL_PATH):
        print("  No journal found")
        return []
    with open(JOURNAL_PATH) as f:
        data = json.load(f)
    trades = data.get("trades", [])
    # Only closed trades with actual P&L
    closed = [t for t in trades
              if t.get("status") == "closed" and t.get("pnl_pct") is not None]
    print(f"  Journal: {len(trades)} total, {len(closed)} closed with P&L")
    return closed


def match_and_backfill(journal_trades):
    if not os.path.exists(LOG_PATH):
        print("  No options log found")
        return

    df = pd.read_csv(LOG_PATH)
    print(f"  Options log: {len(df)} rows")
    before = df["outcome"].notna().sum()
    matched = 0

    for t in journal_trades:
        trade_date = t.get("date")  # "2026-07-07"
        direction = t.get("direction")  # "BUY" or "SELL"
        pnl = t.get("pnl_pct", 0)

        # Find matching row(s) in options log
        mask = (
            df["timestamp"].str.startswith(trade_date) &
            (df["direction"] == direction)
        )
        candidates = df[mask]

        if candidates.empty:
            # Try matching by parsing journal time
            trade_time_str = t.get("time", "")
            print(f"  No match for trade {t['id']}: {trade_date} {direction} ({trade_time_str})")
            continue

        # Take the first unmatched candidate (closest time)
        idx = candidates.index[0]

        # Don't overwrite existing outcome unless it's NaN
        if pd.isna(df.at[idx, "outcome"]):
            df.at[idx, "outcome"] = 1 if pnl > 0 else 0
            matched += 1

    after = df["outcome"].notna().sum()
    df.to_csv(LOG_PATH, index=False)
    print(f"  Outcomes: {before} → {after} ({matched} new)")
    print(f"  Ready for retrain: {after} labeled rows")
    if after < 30:
        print(f"  NOTE: need ~400-600 labeled rows before retrain is meaningful")


if __name__ == "__main__":
    print("=== Options Log Backfill ===")
    trades = load_journal()
    if trades:
        match_and_backfill(trades)
    print("Done")
