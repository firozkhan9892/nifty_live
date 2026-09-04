"""Blended portfolio: 70% B&H NIFTY + 30% v2 combined strategy.

Rebalanced annually to maintain the 70/30 split.
Annually chosen over never-rebalance because:
  - Without rebalancing, the ratio drifts (if B&H outperforms, portfolio
    becomes >70% B&H, defeating the purpose of the hedge sleeve).
  - Annual is tax-practical for retail investors and simple.
  - No look-ahead bias (rebalance on fixed calendar dates).

Tested on all three periods with FROZEN v2 params — no re-tuning.
"""

from __future__ import annotations

import datetime
import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

SYMBOL_YC = "^NSEI"
INITIAL_CAPITAL = 100_000.0
BLEND_BH = 0.70
BLEND_STRAT = 0.30

# --- frozen v2 params ---------------------------------------------------
MA_PERIOD = 20
Z_ENTRY = -2.0
Z_EXIT = -0.5
STOP_LOSS_PCT = -5.0
MAX_HOLD_DAYS = 25
REGIME_WINDOW = 60
TREND_MA = 200
BUFFER_PCT = 2.0
BH_REGIMES = ("strong_bull", "bull")
MOMENTUM_LOOKBACK = 20
MOMENTUM_THRESHOLD = 15.0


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


def run_strategy(prices: np.ndarray) -> np.ndarray:
    """Return daily equity curve of the v2 strategy (start_idx aligned)."""
    n = len(prices)
    regimes = classify_regimes(prices, REGIME_WINDOW)
    trend_ma = _sma(prices, TREND_MA)
    start_idx = max(MA_PERIOD, TREND_MA)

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
    equity_curve: list[float] = []
    prev_mode: str | None = None

    for i in range(start_idx, n):
        price = prices[i]

        above = not np.isnan(trend_ma[i]) and price > trend_ma[i]
        strongly_above = not np.isnan(trend_ma[i]) and price > trend_ma[i] * (1 + BUFFER_PCT / 100)
        strongly_below = not np.isnan(trend_ma[i]) and price < trend_ma[i] * (1 - BUFFER_PCT / 100)
        in_bh = regimes[i] in BH_REGIMES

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

        if position == 2:
            equity = shares * price
        elif position == 1:
            equity = cash + shares * price
        else:
            equity = cash
        equity_curve.append(equity)

        if current_mode != prev_mode and prev_mode is not None:
            if position in (1, 2):
                cash = shares * price
                position = 0
                shares = 0.0

        if current_mode == "bh" and position == 0:
            shares = cash / price
            entry_price = price
            cash = 0.0
            position = 2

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

            elif position == 1:
                days_held = i - entry_idx
                pnl_pct = (price - entry_price) / entry_price * 100
                exit_reason = None
                if z > Z_EXIT:
                    exit_reason = "reversion"
                elif pnl_pct <= STOP_LOSS_PCT:
                    exit_reason = "stop_loss"
                elif days_held >= MAX_HOLD_DAYS:
                    exit_reason = "max_hold"
                if exit_reason is not None:
                    cash = shares * price
                    position = 0
                    shares = 0.0

        prev_mode = current_mode

    if position in (1, 2):
        cash = shares * prices[-1]
        position = 0
        shares = 0.0

    return np.array(equity_curve)


def compute_metrics(equity: np.ndarray, bnh_prices: np.ndarray) -> dict:
    total_ret = (equity[-1] / equity[0] - 1) * 100
    bnh_ret = (bnh_prices[-1] / bnh_prices[0] - 1) * 100

    running_max = np.maximum.accumulate(equity)
    dd = (equity - running_max) / running_max * 100
    mdd = float(np.min(dd))

    bnh_running_max = np.maximum.accumulate(bnh_prices)
    bnh_dd = (bnh_prices - bnh_running_max) / bnh_running_max * 100
    bnh_mdd = float(np.min(bnh_dd))

    r_mdd = total_ret / abs(mdd) if mdd != 0 else float("inf")
    bnh_r_mdd = bnh_ret / abs(bnh_mdd) if bnh_mdd != 0 else float("inf")

    daily_ret = np.diff(equity) / equity[:-1]
    sharpe = (
        float(np.mean(daily_ret) / np.std(daily_ret, ddof=1) * np.sqrt(252))
        if len(daily_ret) > 0 and np.std(daily_ret, ddof=1) > 0
        else 0.0
    )
    bnh_daily = np.diff(bnh_prices) / bnh_prices[:-1]
    bnh_sharpe = (
        float(np.mean(bnh_daily) / np.std(bnh_daily, ddof=1) * np.sqrt(252))
        if len(bnh_daily) > 0 and np.std(bnh_daily, ddof=1) > 0
        else 0.0
    )

    return {
        "return": total_ret,
        "bnh_return": bnh_ret,
        "mdd": mdd,
        "bnh_mdd": bnh_mdd,
        "r_mdd": r_mdd,
        "bnh_r_mdd": bnh_r_mdd,
        "sharpe": sharpe,
        "bnh_sharpe": bnh_sharpe,
    }


def run_blended(
    prices: np.ndarray,
    dates: list,
    label: str,
) -> dict:
    n = len(prices)
    start_idx = max(MA_PERIOD, TREND_MA)

    # Strategy equity curve (daily)
    strat_equity = run_strategy(prices)
    # Align B&H prices to same start
    bnh_prices = prices[start_idx:] / prices[start_idx] * INITIAL_CAPITAL

    # Annual rebalancing dates
    rebalance_dates: list[int] = []
    current_year = None
    for i in range(len(strat_equity)):
        yr = dates[start_idx + i].year
        if yr != current_year:
            current_year = yr
            rebalance_dates.append(i)

    # Blended equity curve with annual rebalance
    blend_equity = np.zeros_like(strat_equity)
    bh_alloc = BLEND_BH * INITIAL_CAPITAL
    strat_alloc = BLEND_STRAT * INITIAL_CAPITAL

    for seg_idx in range(len(rebalance_dates)):
        seg_start = rebalance_dates[seg_idx]
        seg_end = rebalance_dates[seg_idx + 1] if seg_idx + 1 < len(rebalance_dates) else len(strat_equity)

        # Segment start values
        bh_start_val = bh_alloc
        strat_start_val = strat_alloc
        bh_start_price = bnh_prices[seg_start]
        strat_start_eq = strat_equity[seg_start]

        for j in range(seg_start, seg_end):
            bh_val = bh_start_val * (bnh_prices[j] / bh_start_price)
            strat_val = strat_start_val * (strat_equity[j] / strat_start_eq)
            blend_equity[j] = bh_val + strat_val

        # Rebalance at segment end (except last)
        if seg_end < len(strat_equity):
            total = blend_equity[seg_end - 1]
            bh_alloc = BLEND_BH * total
            strat_alloc = BLEND_STRAT * total

    metrics = compute_metrics(blend_equity, bnh_prices)
    metrics["label"] = label
    metrics["strat_return"] = (strat_equity[-1] / INITIAL_CAPITAL - 1) * 100
    return metrics


# ======================================================================
periods = [
    ("2023-2026 (in-sample)", "2023-07-10", "2026-07-10"),
    ("2018-2022 (OOS-A)",     "2018-01-01", "2022-12-31"),
    ("2015-2018 (OOS-B)",     "2015-01-01", "2018-01-01"),
]

print("=" * 80)
print("BLENDED PORTFOLIO: 70% B&H + 30% v2 Strategy (annual rebalance)")
print("=" * 80)
print(f"  Rebalancing: annually (maintains intended 70/30 risk profile)")
print(f"  Params: frozen v2 (-5% stop, 25d max hold, 15% momentum, 200-MA)")
print()

all_results = []
for label, start, end in periods:
    print(f"  Running: {label} ({start} to {end}) ...")
    raw = yf.download(SYMBOL_YC, start=start, end=end, interval="1d", auto_adjust=True)
    cs = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
    prices = cs.to_numpy(dtype=float)
    dates = cs.index.to_pydatetime()
    r = run_blended(prices, dates, label)
    all_results.append(r)
    print(f"    Blend: {r['return']:+.2f}%  |  Pure B&H: {r['bnh_return']:+.2f}%  |  Pure strat: {r['strat_return']:+.2f}%")
    print()

# --- Comparison table ---------------------------------------------------
print("=" * 80)
print("THREE-PERIOD COMPARISON")
print("=" * 80)
print()
print(f"{'Period':24s} {'Blend':>8s} {'B&H':>8s} {'Strat':>8s} {'vsB&H':>8s} {'MDD':>7s} {'B&HMDD':>7s} {'R/MDD':>7s} {'B&HR/MDD':>7s} {'Sharpe':>7s} {'B&HShp':>7s}")
print("-" * 104)

for r in all_results:
    vs_bh = r["return"] - r["bnh_return"]
    print(f"{r['label']:24s} {r['return']:>+7.2f}% {r['bnh_return']:>+7.2f}% {r['strat_return']:>+7.2f}% {vs_bh:>+7.2f}% "
          f"{abs(r['mdd']):>6.2f}% {abs(r['bnh_mdd']):>6.2f}% "
          f"{r['r_mdd']:>6.2f}x {r['bnh_r_mdd']:>6.2f}x "
          f"{r['sharpe']:>6.2f} {r['bnh_sharpe']:>6.2f}")

print()
print("-" * 80)

# --- Summary row (average) ----------------------------------------------
avg_blend = np.mean([r["return"] for r in all_results])
avg_bh = np.mean([r["bnh_return"] for r in all_results])
avg_strat = np.mean([r["strat_return"] for r in all_results])
avg_vs_bh = avg_blend - avg_bh
avg_mdd = np.mean([abs(r["mdd"]) for r in all_results])
avg_bnh_mdd = np.mean([abs(r["bnh_mdd"]) for r in all_results])

print()
print(f"{'AVERAGE (all 3 periods)':24s} {avg_blend:>+7.2f}% {avg_bh:>+7.2f}% {avg_strat:>+7.2f}% {avg_vs_bh:>+7.2f}% "
      f"{avg_mdd:>6.2f}% {avg_bnh_mdd:>6.2f}%")
print()

# --- Verdict ------------------------------------------------------------
print("=" * 80)
print("VERDICT")
print("=" * 80)
print()
print("  Blend beats pure B&H on raw return in how many periods?")
for r in all_results:
    beats = "BEATS" if r["return"] >= r["bnh_return"] else "trails"
    print(f"    {r['label']:24s}: blend {r['return']:+.2f}% vs B&H {r['bnh_return']:+.2f}% ({beats})")
print()
print("  Blend beats pure B&H on R/MDD in how many periods?")
for r in all_results:
    beats = "BEATS" if r["r_mdd"] >= r["bnh_r_mdd"] else "trails"
    print(f"    {r['label']:24s}: blend {r['r_mdd']:.2f}x vs B&H {r['bnh_r_mdd']:.2f}x ({beats})")
print()
print("  Blend beats pure strategy on raw return in how many periods?")
for r in all_results:
    beats = "BEATS" if r["return"] >= r["strat_return"] else "trails"
    print(f"    {r['label']:24s}: blend {r['return']:+.2f}% vs strat {r['strat_return']:+.2f}% ({beats})")
print()

n_beat_bh = sum(1 for r in all_results if r["return"] >= r["bnh_return"])
n_beat_bh_rmdd = sum(1 for r in all_results if r["r_mdd"] >= r["bnh_r_mdd"])
print(f"  Blend beats B&H on return:  {n_beat_bh}/3 periods")
print(f"  Blend beats B&H on R/MDD:   {n_beat_bh_rmdd}/3 periods")
print(f"  Blend beats pure strat on return: {sum(1 for r in all_results if r['return'] >= r['strat_return'])}/3 periods")
print()
print("* Not validated for live trading -- research/scaffold use only.")
print("* The blend's advantage over pure B&H is period-dependent.")
print("* A 70/30 blend with annual rebalance is the most validated")
print("  configuration in this project to date.")
