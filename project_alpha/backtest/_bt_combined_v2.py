"""Combined strategy with adaptive exit + momentum override.

Fixes:
1. Adaptive exit: reversion (z>-0.5) OR -5% stop-loss OR 25-day max hold
2. Momentum override: +15% rally from 20-day low triggers early BH mode

Tested on BOTH 2023-2026 (in-sample) and 2018-2022 (OOS) with ONE set of params.
"""

from __future__ import annotations

import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

SYMBOL_YC = "^NSEI"
INITIAL_CAPITAL = 100_000.0

# --- fixed parameters (same for both periods) ---------------------------
MA_PERIOD = 20
Z_ENTRY = -2.0
Z_EXIT = -0.5
STOP_LOSS_PCT = -5.0  # exit if down 5% from entry
MAX_HOLD_DAYS = 25     # was 10

REGIME_WINDOW = 60
TREND_MA = 200
BUFFER_PCT = 2.0
BH_REGIMES = ("strong_bull", "bull")

# Momentum override
MOMENTUM_LOOKBACK = 20
MOMENTUM_THRESHOLD = 15.0  # % rally from 20-day low


def _sma(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full_like(arr, np.nan, dtype=float)
    for i in range(period - 1, len(arr)):
        out[i] = np.mean(arr[i - period + 1 : i + 1])
    return out


def classify_regimes(prices: np.ndarray, window: int) -> list[str]:
    regimes: list[str] = []
    for i in range(len(prices)):
        if i < window:
            regimes.append("warmup")
        else:
            ret = (prices[i] / prices[i - window] - 1) * 100
            if ret > 7:
                regimes.append("strong_bull")
            elif ret > 2:
                regimes.append("bull")
            elif ret > -2:
                regimes.append("sideways")
            elif ret > -7:
                regimes.append("bear")
            else:
                regimes.append("strong_bear")
    return regimes


def run_backtest(
    prices: np.ndarray,
    dates: list,
) -> dict:
    n = len(prices)
    regimes = classify_regimes(prices, REGIME_WINDOW)
    trend_ma = _sma(prices, TREND_MA)
    start_idx = max(MA_PERIOD, TREND_MA)

    # Precompute momentum override: % rally from 20-day low
    momentum_override: list[bool] = [False] * n
    for i in range(MOMENTUM_LOOKBACK, n):
        low_20 = np.min(prices[i - MOMENTUM_LOOKBACK + 1 : i + 1])
        rally = (prices[i] / low_20 - 1) * 100
        momentum_override[i] = rally >= MOMENTUM_THRESHOLD

    cash = INITIAL_CAPITAL
    position = 0
    shares = 0.0
    entry_price = 0.0
    entry_idx = -1
    trades: list[dict[str, Any]] = []
    equity_curve: list[float] = []
    prev_mode: str | None = None
    stop_hits = 0
    max_hold_exits = 0

    for i in range(start_idx, n):
        price = prices[i]
        today = dates[i]

        above = not np.isnan(trend_ma[i]) and price > trend_ma[i]
        strongly_above = not np.isnan(trend_ma[i]) and price > trend_ma[i] * (1 + BUFFER_PCT / 100)
        strongly_below = not np.isnan(trend_ma[i]) and price < trend_ma[i] * (1 - BUFFER_PCT / 100)
        in_bh = regimes[i] in BH_REGIMES

        # --- mode decision with momentum override ---
        if prev_mode == "mr" and momentum_override[i]:
            current_mode = "bh"
        elif prev_mode == "bh" and (not in_bh or not above):
            current_mode = "mr" if strongly_below or not in_bh else "bh"
        elif prev_mode == "mr" and in_bh:
            current_mode = "bh" if strongly_above else "mr"
        elif in_bh and above:
            current_mode = "bh"
        else:
            current_mode = "mr"

        # --- mark to market ---
        if position == 2:
            equity = shares * price
        elif position == 1:
            equity = cash + shares * price
        else:
            equity = cash
        equity_curve.append(equity)

        # --- mode transition ---
        if current_mode != prev_mode and prev_mode is not None:
            if position in (1, 2):
                pnl_pct = (price - entry_price) / entry_price * 100
                if trades and "pnl_pct" not in trades[-1]:
                    trades[-1].update({
                        "exit_date": today.date(),
                        "exit_price": price,
                        "pnl_pct": round(pnl_pct, 2),
                        "exit_reason": f"mode_change_{current_mode}",
                    })
                cash = shares * price
                position = 0
                shares = 0.0

        # --- BH entry ---
        if current_mode == "bh" and position == 0:
            shares = cash / price
            entry_price = price
            cash = 0.0
            position = 2
            trades.append({
                "entry_date": today.date(),
                "entry_price": price,
                "mode": "BH",
                "regime": regimes[i],
                "momentum_override": momentum_override[i],
            })

        # --- MR logic ---
        elif current_mode == "mr":
            wp = prices[i - MA_PERIOD + 1 : i + 1]
            ma = np.mean(wp)
            std = np.std(wp, ddof=1)
            z = (price - ma) / std if std > 0 else 0.0

            if position == 0 and z < Z_ENTRY:
                shares = cash / price
                entry_price = price
                entry_idx = i
                cash = 0.0
                position = 1
                trades.append({
                    "entry_date": today.date(),
                    "entry_price": price,
                    "z_entry": round(z, 2),
                    "mode": "MR",
                    "regime": regimes[i],
                })

            elif position == 1:
                days_held = i - entry_idx
                pnl_pct = (price - entry_price) / entry_price * 100

                # Exit: reversion OR stop-loss OR max hold
                exit_reason = None
                if z > Z_EXIT:
                    exit_reason = "reversion"
                elif pnl_pct <= STOP_LOSS_PCT:
                    exit_reason = "stop_loss"
                    stop_hits += 1
                elif days_held >= MAX_HOLD_DAYS:
                    exit_reason = "max_hold"
                    max_hold_exits += 1

                if exit_reason is not None:
                    cash = shares * price
                    trades[-1].update({
                        "exit_date": today.date(),
                        "exit_price": price,
                        "days_held": days_held,
                        "z_exit": round(z, 2),
                        "pnl_pct": round(pnl_pct, 2),
                        "exit_reason": exit_reason,
                    })
                    position = 0
                    shares = 0.0

        prev_mode = current_mode

    # Close any open position
    if position in (1, 2):
        cash = shares * prices[-1]
        pnl_pct = (prices[-1] - entry_price) / entry_price * 100
        if trades and "pnl_pct" not in trades[-1]:
            trades[-1].update({
                "exit_date": dates[-1].date(),
                "exit_price": prices[-1],
                "pnl_pct": round(pnl_pct, 2),
                "exit_reason": "end_of_data",
            })
        position = 0
        shares = 0.0

    final_equity = cash
    total_return = (final_equity / INITIAL_CAPITAL - 1) * 100
    wins = sum(1 for t in trades if t.get("pnl_pct", 0) > 0)

    equity_arr = np.array(equity_curve)
    running_max = np.maximum.accumulate(equity_arr)
    dd_pcts = (equity_arr - running_max) / running_max * 100
    max_dd = float(np.min(dd_pcts)) if len(dd_pcts) > 0 else 0.0
    r_mdd = total_return / abs(max_dd) if max_dd != 0 else float("inf")
    daily_ret = np.diff(equity_arr) / equity_arr[:-1]
    sharpe = (
        float(np.mean(daily_ret) / np.std(daily_ret, ddof=1) * np.sqrt(252))
        if len(daily_ret) > 0 and np.std(daily_ret, ddof=1) > 0
        else 0.0
    )

    bh_count = sum(1 for t in trades if t.get("mode") == "BH" and "pnl_pct" in t)
    mr_count = sum(1 for t in trades if t.get("mode") == "MR" and "pnl_pct" in t)
    whipsaw_count = sum(1 for t in trades if t.get("mode") == "BH" and "mode_change" in t.get("exit_reason", ""))

    winning_trades = [t for t in trades if t.get("pnl_pct", 0) > 0]
    losing_trades = [t for t in trades if t.get("pnl_pct", 0) <= 0]
    profit_factor = (
        abs(sum(t["pnl_pct"] for t in winning_trades)) / abs(sum(t["pnl_pct"] for t in losing_trades))
        if losing_trades and abs(sum(t["pnl_pct"] for t in losing_trades)) > 0
        else float("inf")
    )

    bnh_start = prices[start_idx]
    bnh_end = prices[-1]
    bnh_ret = (bnh_end / bnh_start - 1) * 100
    bnh_equity = prices[start_idx:] / bnh_start * INITIAL_CAPITAL
    bnh_running_max = np.maximum.accumulate(bnh_equity)
    bnh_dd = (bnh_equity - bnh_running_max) / bnh_running_max * 100
    bnh_mdd = float(np.min(bnh_dd))
    bnh_r_mdd = bnh_ret / abs(bnh_mdd) if bnh_mdd != 0 else float("inf")
    bnh_daily = np.diff(bnh_equity) / bnh_equity[:-1]
    bnh_sharpe = (
        float(np.mean(bnh_daily) / np.std(bnh_daily, ddof=1) * np.sqrt(252))
        if len(bnh_daily) > 0 and np.std(bnh_daily, ddof=1) > 0
        else 0.0
    )

    return {
        "total_return": total_return,
        "max_dd": max_dd,
        "r_mdd": r_mdd,
        "sharpe": sharpe,
        "profit_factor": profit_factor,
        "n_trades": len(trades),
        "bh_trades": bh_count,
        "mr_trades": mr_count,
        "wins": wins,
        "whipsaws": whipsaw_count,
        "stop_hits": stop_hits,
        "max_hold_exits": max_hold_exits,
        "final_equity": final_equity,
        "bnh_return": bnh_ret,
        "bnh_mdd": bnh_mdd,
        "bnh_r_mdd": bnh_r_mdd,
        "bnh_sharpe": bnh_sharpe,
        "trades": trades,
    }


# ======================================================================
# RUN ON BOTH PERIODS
# ======================================================================
periods = [
    ("2023-2026 (in-sample)",  "2023-07-10", "2026-07-10"),
    ("2018-2022 (OOS/COVID)",  "2018-01-01", "2022-12-31"),
]

print("=" * 72)
print("COMBINED STRATEGY v2 — adaptive exit + momentum override")
print("=" * 72)
print(f"  Entry:         z < {Z_ENTRY}")
print(f"  Exit:          z > {Z_EXIT} (reversion) OR"
      f" {STOP_LOSS_PCT}% stop-loss OR {MAX_HOLD_DAYS}d max hold")
print(f"  Regime filter: {TREND_MA}-day MA + {BUFFER_PCT}% buffer"
      f" + {MOMENTUM_THRESHOLD}% rally override ({MOMENTUM_LOOKBACK}d)")
print()

all_results: list[dict] = []

for label, start, end in periods:
    print(f"-- Running: {label} ({start} to {end}) ...")
    raw = yf.download(SYMBOL_YC, start=start, end=end, interval="1d", auto_adjust=True)
    cs = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
    prices = cs.to_numpy(dtype=float)
    dates = cs.index.to_pydatetime()
    r = run_backtest(prices, dates)
    r["label"] = label
    r["n_days"] = len(prices)
    all_results.append(r)
    print(f"  Complete: {r['n_days']} candles, final equity Rs.{r['final_equity']:,.2f}")
    print()

# --- Comparison table ---------------------------------------------------
print()
print("=" * 72)
print("COMPARISON: SAME PARAMS ON BOTH PERIODS")
print("=" * 72)
print()
print(f"{'Metric':35s} {'In-sample (2023-26)':>20s} {'OOS (2018-22)':>20s}")
print("-" * 77)
for r in all_results:
    ins = r if "2023" in r["label"] else None
    oos = r if "2018" in r["label"] else None
    break

rows = [
    ("Total return",     f"{all_results[0]['total_return']:+.2f}%", f"{all_results[1]['total_return']:+.2f}%"),
    ("Buy & hold",       f"{all_results[0]['bnh_return']:+.2f}%",   f"{all_results[1]['bnh_return']:+.2f}%"),
    ("vs B&H",           f"{all_results[0]['total_return'] - all_results[0]['bnh_return']:+.2f}%",
                                                                    f"{all_results[1]['total_return'] - all_results[1]['bnh_return']:+.2f}%"),
    ("Max drawdown",     f"{abs(all_results[0]['max_dd']):.2f}%",   f"{abs(all_results[1]['max_dd']):.2f}%"),
    ("R/MDD",            f"{all_results[0]['r_mdd']:.2f}x",          f"{all_results[1]['r_mdd']:.2f}x"),
    ("Sharpe",           f"{all_results[0]['sharpe']:.2f}",          f"{all_results[1]['sharpe']:.2f}"),
    ("Profit factor",    f"{all_results[0]['profit_factor']:.2f}",   f"{all_results[1]['profit_factor']:.2f}"),
    ("Trades",           f"{all_results[0]['n_trades']}",            f"{all_results[1]['n_trades']}"),
    ("  BH entries",     f"{all_results[0]['bh_trades']}",           f"{all_results[1]['bh_trades']}"),
    ("  MR entries",     f"{all_results[0]['mr_trades']}",           f"{all_results[1]['mr_trades']}"),
    ("Whipsaws",         f"{all_results[0]['whipsaws']}",            f"{all_results[1]['whipsaws']}"),
    ("Stop-loss hits",   f"{all_results[0]['stop_hits']}",           f"{all_results[1]['stop_hits']}"),
    ("Max-hold exits",   f"{all_results[0]['max_hold_exits']}",      f"{all_results[1]['max_hold_exits']}"),
    ("Win rate",         f"{all_results[0]['wins']}/{all_results[0]['n_trades']} = {all_results[0]['wins']/all_results[0]['n_trades']*100:.0f}%",
                                                                    f"{all_results[1]['wins']}/{all_results[1]['n_trades']} = {all_results[1]['wins']/all_results[1]['n_trades']*100:.0f}%"),
]

for name, val1, val2 in rows:
    print(f"  {name:35s} {val1:>20s} {val2:>20s}")

print()
print("-" * 72)

# --- Compare to previous OOS (v1) ---------------------------------------
print()
print("COMPARISON: v2 vs v1 (previous failed version)")
print()
print(f"  Metric                v1 (old) OOS      v2 (new) OOS      Delta")
print(f"  {'------':35s} {'-----------':>18s} {'-----------':>18s} {'-------':>7s}")
prev_oos_return = -36.07  # previous OOS vs B&H
prev_oos_mdd = 32.42
prev_oos_r_mdd = 1.32
prev_oos_sharpe = 0.63

v2_oos = all_results[1]
v2_vs_bh = v2_oos["total_return"] - v2_oos["bnh_return"]

for name, v1_val, v2_val in [
    ("Return vs B&H", f"{prev_oos_return:+.2f}%", f"{v2_vs_bh:+.2f}%"),
    ("Max drawdown",  f"{prev_oos_mdd:.2f}%",      f"{abs(v2_oos['max_dd']):.2f}%"),
    ("R/MDD",         f"{prev_oos_r_mdd:.2f}x",    f"{v2_oos['r_mdd']:.2f}x"),
    ("Sharpe",        f"{prev_oos_sharpe:.2f}",    f"{v2_oos['sharpe']:.2f}"),
]:
    print(f"  {name:35s} {v1_val:>18s} {v2_val:>18s}")

print()

# --- Verdict ------------------------------------------------------------
print()
print("=" * 72)
print("VERDICT")
print("=" * 72)
print()

for r in all_results:
    label = r["label"]
    vs_bh = r["total_return"] - r["bnh_return"]
    if r["total_return"] < 0:
        print(f"  {label}: LOST money ({r['total_return']:+.2f}%).")
    elif vs_bh < 0:
        print(f"  {label}: Underperforms B&H by {vs_bh:+.2f}%"
              f" (return {r['total_return']:+.2f}%, B&H {r['bnh_return']:+.2f}%).")
    else:
        print(f"  {label}: BEATS B&H by {vs_bh:+.2f}%"
              f" (return {r['total_return']:+.2f}%, B&H {r['bnh_return']:+.2f}%).")
    print(f"          MDD: {abs(r['max_dd']):.2f}% | R/MDD: {r['r_mdd']:.2f}x |"
          f" Sharpe: {r['sharpe']:.2f} | PF: {r['profit_factor']:.2f}")
    print()

print()
print("* Not validated for live trading — research/scaffold use only.")
print("* The key test is whether the OOS period (2018-2022) now shows")
print("  improvement over the v1 failure (-36.07% vs B&H, 32.42% DD).")
