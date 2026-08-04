"""Deduplicate trade_journal.json and options_ft_log.csv.

Removes entries within 25 min of each other with same direction
and similar entry price (<0.1% diff). Reports corrected stats.

Usage:
    python dedup_signals.py [--dry-run]
"""
import os, sys, json
import pandas as pd
from datetime import datetime, timezone, timedelta

BASE = os.path.dirname(__file__)
IST = timezone(timedelta(hours=5, minutes=30))
MIN_GAP = 25
PRICE_TOLERANCE_PCT = 0.1


def dedup_journal(dry_run=False):
    path = os.path.join(BASE, "trade_journal.json")
    if not os.path.exists(path):
        print("  No journal found")
        return 0, 0
    with open(path) as f:
        data = json.load(f)
    trades = data["trades"]
    kept = []
    removed = 0
    for t in trades:
        t_time = t.get("time", "")
        try:
            t_dt = datetime.strptime(t_time, "%Y-%m-%d %I:%M %p").replace(tzinfo=IST)
        except (ValueError, IndexError):
            kept.append(t)
            continue
        is_dup = False
        for k in kept:
            k_time = k.get("time", "")
            try:
                k_dt = datetime.strptime(k_time, "%Y-%m-%d %I:%M %p").replace(tzinfo=IST)
            except (ValueError, IndexError):
                continue
            elapsed = abs((t_dt - k_dt).total_seconds()) / 60
            if elapsed < MIN_GAP and t["direction"] == k["direction"]:
                price_diff = abs(t["entry"] - k["entry"]) / max(abs(k["entry"]), 1) * 100
                if price_diff < PRICE_TOLERANCE_PCT:
                    is_dup = True
                    break
        if is_dup:
            removed += 1
        else:
            kept.append(t)
    if not dry_run:
        data["trades"] = kept
        data["total"] = len(kept)
        data["correct"] = sum(1 for t in kept if t["status"] == "correct")
        data["wrong"] = sum(1 for t in kept if t["status"] == "wrong")
        data["pending"] = sum(1 for t in kept if t["status"] == "pending")
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"  Journal: {len(trades)} -> {len(kept)} ({removed} dups removed)")
    else:
        print(f"  Journal DRY RUN: {len(trades)} -> {len(kept)} ({removed} would be removed)")
    return len(kept), removed


def dedup_options_log(dry_run=False):
    path = os.path.join(BASE, "data", "options_ft_log.csv")
    if not os.path.exists(path):
        print("  No options log found")
        return 0, 0
    df = pd.read_csv(path)
    before = len(df)
    # Mark duplicates: same direction within 25 min and similar ltp
    df["_ts"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("_ts").reset_index(drop=True)
    keep_mask = [True] * len(df)
    for i in range(len(df)):
        if not keep_mask[i]:
            continue
        for j in range(i + 1, len(df)):
            if not keep_mask[j]:
                continue
            elapsed = (df.iloc[j]["_ts"] - df.iloc[i]["_ts"]).total_seconds() / 60
            if elapsed >= MIN_GAP:
                break
            if df.iloc[j]["direction"] == df.iloc[i]["direction"]:
                p1 = float(df.iloc[i]["ltp"])
                p2 = float(df.iloc[j]["ltp"])
                price_diff = abs(p2 - p1) / max(abs(p1), 1) * 100
                if price_diff < PRICE_TOLERANCE_PCT:
                    keep_mask[j] = False
    df_clean = df[keep_mask].drop(columns=["_ts"]).reset_index(drop=True)
    if not dry_run:
        df_clean.to_csv(path, index=False)
        print(f"  Options log: {before} -> {len(df_clean)} ({before - len(df_clean)} dups removed)")
    else:
        print(f"  Options log DRY RUN: {before} -> {len(df_clean)} ({before - len(df_clean)} would be removed)")
    return len(df_clean), before - len(df_clean)


def compute_stats():
    path = os.path.join(BASE, "trade_journal.json")
    if not os.path.exists(path):
        return
    with open(path) as f:
        data = json.load(f)
    executed = [t for t in data["trades"] if t["status"] in ("correct", "wrong")]
    wins = sum(1 for t in executed if t["status"] == "correct")
    total = len(executed)
    wr = wins / total * 100 if total > 0 else 0
    pnl = sum(t.get("pnl_pct", 0) for t in executed if t.get("pnl_pct") is not None)
    print(f"\n  === Corrected Stats ===")
    print(f"  Total journal entries: {data.get('total', len(data['trades']))}")
    print(f"  Executed (closed):     {total}")
    print(f"  Wins:                  {wins}")
    print(f"  Losses:                {total - wins}")
    print(f"  Win Rate:              {wr:.1f}%")
    print(f"  Net P&L:               {pnl:+.2f}%")
    print(f"  Pending:               {sum(1 for t in data['trades'] if t['status'] == 'pending')}")
    print()


if __name__ == "__main__":
    dry_run = "--dry-run" in sys.argv
    print(f"=== Signal Deduplication {'DRY RUN' if dry_run else 'LIVE'} ===")
    jk, jr = dedup_journal(dry_run)
    ok, o_r = dedup_options_log(dry_run)
    if jk:
        compute_stats()
    print("Done")
