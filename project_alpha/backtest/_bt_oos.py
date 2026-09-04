"""Out-of-sample backtest: 200-day MA + 2% buffer strategy on 2018-2022.

Parameters are EXACTLY the same as the 2023-2026 run — no tuning.
Period covers: 2018 NBFC crisis, 2020 COVID crash, 2020-2021 recovery.
"""

from __future__ import annotations

import datetime
import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

SYMBOL_YC = "^NSEI"
MA_PERIOD = 20
Z_ENTRY = -2.0
Z_EXIT = -0.5
MAX_HOLD_DAYS = 10
INITIAL_CAPITAL = 100_000.0
REGIME_WINDOW = 60
TREND_MA = 200
BUFFER_PCT = 2.0
BH_REGIMES = ("strong_bull", "bull")

START_DATE = "2018-01-01"
END_DATE = "2022-12-31"

print("=" * 60)
print("NIFTY COMBINED STRATEGY — OUT-OF-SAMPLE TEST")
print("=" * 60)
print(f"Period:   {START_DATE} to {END_DATE}")
print(f"Params:   {TREND_MA}-day MA, +/-{BUFFER_PCT}% buffer")
print(f"          MR: z entry={Z_ENTRY}, z exit={Z_EXIT}, max hold={MAX_HOLD_DAYS}d")
print(f"          BH: price > {TREND_MA}-MA & regime in {BH_REGIMES}")
print(f"Strategy: UNCHANGED from 2023-2026 tuning")
print()

raw = yf.download(SYMBOL_YC, start=START_DATE, end=END_DATE, interval="1d", auto_adjust=True)
close_series = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
prices = close_series.to_numpy(dtype=float)
dates = close_series.index.to_pydatetime()
n = len(prices)

print(f"Data: {n} daily candles")
print(f"Range: {dates[0].date()} -> {dates[-1].date()}")
print(f"Close: {prices[0]:,.2f} -> {prices[-1]:,.2f}")
print()


# --- helpers (copied, no changes) ---------------------------------------
def _sma(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full_like(arr, np.nan, dtype=float)
    for i in range(period - 1, len(arr)):
        out[i] = np.mean(arr[i - period + 1 : i + 1])
    return out


# --- classify regimes ---------------------------------------------------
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


# --- backtest (same logic as variant C) ----------------------------------
regimes = classify_regimes(prices, REGIME_WINDOW)
trend_ma = _sma(prices, TREND_MA)
start_idx = max(MA_PERIOD, TREND_MA)

cash = INITIAL_CAPITAL
position = 0
shares = 0.0
entry_price = 0.0
entry_idx = -1
trades: list[dict[str, Any]] = []
equity_curve: list[float] = []
prev_mode: str | None = None
exposure_days = 0

for i in range(start_idx, n):
    price = prices[i]
    today = dates[i]

    above = not np.isnan(trend_ma[i]) and price > trend_ma[i]
    strongly_above = not np.isnan(trend_ma[i]) and price > trend_ma[i] * (1 + BUFFER_PCT / 100)
    strongly_below = not np.isnan(trend_ma[i]) and price < trend_ma[i] * (1 - BUFFER_PCT / 100)
    in_bh_regime = regimes[i] in BH_REGIMES

    # Mode decision with hysteresis
    if prev_mode == "bh" and (not in_bh_regime or not above):
        current_mode = "mr" if strongly_below or not in_bh_regime else "bh"
    elif prev_mode == "mr" and in_bh_regime:
        current_mode = "bh" if strongly_above else "mr"
    elif in_bh_regime and above:
        current_mode = "bh"
    else:
        current_mode = "mr"

    # Mark to market
    if position == 2:
        equity = shares * price
    elif position == 1:
        equity = cash + shares * price
    else:
        equity = cash
    equity_curve.append(equity)

    # Mode transition
    if current_mode != prev_mode and prev_mode is not None:
        if position == 2 or position == 1:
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

    # BH entry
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
        })

    # MR logic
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
            if z > Z_EXIT or days_held >= MAX_HOLD_DAYS:
                cash = shares * price
                pnl_pct = (price - entry_price) / entry_price * 100
                trades[-1].update({
                    "exit_date": today.date(),
                    "exit_price": price,
                    "days_held": days_held,
                    "z_exit": round(z, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "exit_reason": "reversion" if z > Z_EXIT else "max_hold",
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
max_dd = float(np.min(dd_pcts))
r_mdd = total_return / abs(max_dd) if max_dd != 0 else float("inf")
daily_ret = np.diff(equity_arr) / equity_arr[:-1]
sharpe = (
    float(np.mean(daily_ret) / np.std(daily_ret, ddof=1) * np.sqrt(252))
    if len(daily_ret) > 0 and np.std(daily_ret, ddof=1) > 0
    else 0.0
)

bh_count = sum(1 for t in trades if t.get("mode") == "BH" and "pnl_pct" in t)
mr_count = sum(1 for t in trades if t.get("mode") == "MR" and "pnl_pct" in t)
whitesaw_trades = [t for t in trades if t.get("mode") == "BH" and "mode_change" in t.get("exit_reason", "")]
whipsaw_count = len(whitesaw_trades)

winning_trades = [t for t in trades if t.get("pnl_pct", 0) > 0]
losing_trades = [t for t in trades if t.get("pnl_pct", 0) <= 0]
profit_factor = (
    abs(sum(t["pnl_pct"] for t in winning_trades)) / abs(sum(t["pnl_pct"] for t in losing_trades))
    if losing_trades and abs(sum(t["pnl_pct"] for t in losing_trades)) > 0
    else float("inf")
)

bn_start = prices[start_idx]
bn_end = prices[-1]
bnh_ret = (bn_end / bn_start - 1) * 100
bnh_equity = prices[start_idx:] / bn_start * INITIAL_CAPITAL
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

# --- regime breakdown (daily contribution) -------------------------------
eq_regimes = regimes[start_idx:]
daily_strat = np.diff(equity_arr) / equity_arr[:-1] * 100
daily_bnh = np.diff(prices[start_idx:]) / prices[start_idx:-1] * 100

regime_order = ["strong_bull", "bull", "sideways", "bear", "strong_bear"]
regime_labels = ["Strong Bull", "Bull", "Sideways", "Bear", "Strong Bear"]

print("-- Regime Breakdown (2018-2022) --")
for reg, label in zip(regime_order, regime_labels):
    mask = np.array([r == reg for r in eq_regimes[1:]], dtype=bool)
    reg_days = int(np.sum(mask))
    if reg_days == 0:
        continue
    strat_r = float(np.sum(daily_strat[mask]))
    bnh_r = float(np.sum(daily_bnh[mask]))
    rt = [t for t in trades if t.get("regime") == reg]
    print(f"  {label:15s}  {reg_days:4d}d  strat={strat_r:+7.2f}%  B&H={bnh_r:+7.2f}%  trades={len(rt)}")
    for t in rt:
        pnl = t.get("pnl_pct", 0)
        print(f"    {t['entry_date']}  {t.get('mode','?'):2s}  {t.get('exit_reason','?'):20s}  pnl={pnl:+7.2f}%")
    print()
print()

# --- report -------------------------------------------------------------
print("-- RESULTS --")
print()
print(f"  Period:          {START_DATE} to {END_DATE}")
print(f"  Strategy:        200-day MA + {BUFFER_PCT}% buffer + regime filter")
print()
print(f"  Initial capital: Rs.{INITIAL_CAPITAL:,.0f}")
print(f"  Final equity:    Rs.{final_equity:,.2f}")
print(f"  Total return:    {total_return:+.2f}%")
print(f"  Buy & hold:       {bnh_ret:+.2f}%")
print(f"  vs B&H:           {total_return - bnh_ret:+.2f}%")
print(f"  Trades:           {len(trades)} ({bh_count} BH, {mr_count} MR)")
print(f"  Whipsaws:         {whipsaw_count} (mode-change round trips)")
print(f"  Win rate:         {wins}/{len(trades)} = {wins/len(trades)*100:.1f}%")
print(f"  Profit factor:    {profit_factor:.2f}")
print(f"  Max drawdown:     {abs(max_dd):.2f}%")
print(f"  Return/DD ratio:  {r_mdd:.2f}x")
print(f"  Sharpe (ann.):    {sharpe:.2f}")
print()

# --- comparison to in-sample --------------------------------------------
print("-- COMPARISON (same params, different periods) --")
print()
print(f"                         In-sample (2023-26)   Out-of-sample (2018-22)")
print(f"                         -------------------   -----------------------")
print(f"  Total return           +14.53%               {total_return:+7.2f}%")
print(f"  Buy & hold              +6.77%               {bnh_ret:+7.2f}%")
print(f"  vs B&H                  +7.76%               {total_return - bnh_ret:+7.2f}%")
print(f"  Max drawdown            7.01%                {abs(max_dd):7.2f}%")
print(f"  R/MDD                   2.07x                {r_mdd:7.2f}x")
print(f"  Sharpe                  0.72                 {sharpe:7.2f}")
print(f"  Profit factor           2.24                 {profit_factor:7.2f}")
print(f"  Trades                  20                   {len(trades):5d}")
print(f"  Whipsaws                11                   {whipsaw_count:5d}")
print()

# --- verdict ------------------------------------------------------------
print("-- VERDICT --")
print()
if total_return < 0:
    print("  Strategy LOST money in the test period.")
elif total_return < bnh_ret:
    print("  Strategy UNDERPERFORMS buy-and-hold in this period.")
else:
    print("  Strategy BEATS buy-and-hold in this period.")

if r_mdd > bnh_r_mdd:
    print(f"  Risk-adjusted (R/MDD): {r_mdd:.2f}x vs B&H {bnh_r_mdd:.2f}x — BETTER")
else:
    print(f"  Risk-adjusted (R/MDD): {r_mdd:.2f}x vs B&H {bnh_r_mdd:.2f}x — WORSE")

if sharpe > bnh_sharpe:
    print(f"  Sharpe: {sharpe:.2f} vs B&H {bnh_sharpe:.2f} — BETTER")
else:
    print(f"  Sharpe: {sharpe:.2f} vs B&H {bnh_sharpe:.2f} — WORSE")

print()
print("  Key question: Does the strategy hold up on data it was never")
print("  tuned on? Or does it fail outside the original 2023-26 window?")
print()
print("* Not validated for live trading -- research/scaffold use only.")
