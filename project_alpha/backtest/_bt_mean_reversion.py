"""Standalone backtest: rule-based mean-reversion on NIFTY daily data.

No ML -- pure z-score logic.
Entry: price is 2+ std devs below its 20-day moving average (z < -2)
Exit: price reverts to within 0.5 std dev of the mean, or 10 days max

Also breaks down the backtest period into market regimes and reports
strategy vs buy-and-hold separately for each regime.
"""

from __future__ import annotations

import datetime
import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

SYMBOL_YC = "^NSEI"
SYMBOL_NAME = "NIFTY"
MA_PERIOD = 20
Z_ENTRY = -2.0
Z_EXIT = -0.5
MAX_HOLD_DAYS = 10
INITIAL_CAPITAL = 100_000.0
REGIME_WINDOW = 60  # trading days (~3 months)

print("=" * 60)
print("NIFTY MEAN-REVERSION BACKTEST (rule-based)")
print("=" * 60)

raw = yf.download(SYMBOL_YC, period="3y", interval="1d", auto_adjust=True)
close_series = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]

prices = close_series.to_numpy(dtype=float)
dates = close_series.index.to_pydatetime()
n = len(prices)

print(f"\nData: {n} daily candles")
print(f"Range: {dates[0].date()} -> {dates[-1].date()}")
print(f"Close: {prices[0]:,.2f} -> {prices[-1]:,.2f}")
print()

# --- classify market regimes (60-day rolling windows) --------------------
# Regime for day i is based on price change % over [i-REGIME_WINDOW, i]
regimes: list[str] = []
for i in range(n):
    if i < REGIME_WINDOW:
        regimes.append("warmup")
    else:
        ret = (prices[i] / prices[i - REGIME_WINDOW] - 1) * 100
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

# --- trade simulation ---------------------------------------------------
cash = INITIAL_CAPITAL
position = 0
shares = 0.0
entry_price = 0.0
entry_idx = -1
trades: list[dict[str, Any]] = []
equity_curve: list[float] = []
peak_curve: list[float] = []
exposure_days = 0

for i in range(MA_PERIOD, n):
    price = prices[i]
    today = dates[i]

    window = prices[i - MA_PERIOD + 1 : i + 1]
    ma = np.mean(window)
    std = np.std(window, ddof=1)
    z = (price - ma) / std if std > 0 else 0.0

    if position == 1:
        equity = cash + shares * price
        exposure_days += 1
    else:
        equity = cash
    equity_curve.append(equity)
    peak_curve.append(max(peak_curve[-1], equity) if peak_curve else equity)

    if position == 0 and z < Z_ENTRY:
        shares = cash / price
        entry_price = price
        entry_idx = i
        cash = 0.0
        position = 1
        entry_regime = regimes[i] if i < len(regimes) else "unknown"
        trades.append({
            "entry_date": today.date(),
            "entry_price": price,
            "z_entry": round(z, 2),
            "regime": entry_regime,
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

if position == 1:
    final_price = prices[-1]
    cash = shares * final_price
    pnl_pct = (final_price - entry_price) / entry_price * 100
    days_held = n - 1 - entry_idx
    trades[-1].update({
        "exit_date": dates[-1].date(),
        "exit_price": final_price,
        "days_held": days_held,
        "z_exit": 0.0,
        "pnl_pct": round(pnl_pct, 2),
        "exit_reason": "end_of_data",
    })
    position = 0
    shares = 0.0

final_equity = cash
total_return_pct = (final_equity / INITIAL_CAPITAL - 1) * 100
wins = sum(1 for t in trades if t.get("pnl_pct", 0) > 0)

equity_arr = np.array(equity_curve)
running_max = np.maximum.accumulate(equity_arr)
dd_pcts = (equity_arr - running_max) / running_max * 100
max_dd = float(np.min(dd_pcts)) if len(dd_pcts) > 0 else 0.0

bnh_start = prices[MA_PERIOD]
bnh_end = prices[-1]
bnh_return = (bnh_end / bnh_start - 1) * 100

# --- per-regime breakdown ------------------------------------------------
# Compute per-regime contribution using daily returns
eq_start_idx = MA_PERIOD
eq_regimes = regimes[eq_start_idx:]

# Daily strategy returns (percentage)
daily_strat_ret = np.diff(equity_arr) / equity_arr[:-1] * 100
daily_bnh_ret = np.diff(prices[eq_start_idx:]) / prices[eq_start_idx:-1] * 100
regime_daily = eq_regimes[1:]  # align with diff (n-1 entries)

regime_order = ["strong_bull", "bull", "sideways", "bear", "strong_bear"]
regime_labels = ["Strong Bull", "Bull", "Sideways", "Bear", "Strong Bear"]

print("-- Regime Breakdown --")
print(f"  Regime window: {REGIME_WINDOW} trading days (~3 months)")
print()

for reg, label in zip(regime_order, regime_labels):
    mask = np.array([r == reg for r in regime_daily], dtype=bool)
    reg_days = int(np.sum(mask))
    if reg_days == 0:
        continue

    strat_ret = float(np.sum(daily_strat_ret[mask]))
    bnh_ret = float(np.sum(daily_bnh_ret[mask]))

    reg_trades = [t for t in trades if t.get("regime") == reg]
    n_trades = len(reg_trades)
    reg_wins = sum(1 for t in reg_trades if t.get("pnl_pct", 0) > 0)

    print(f"  {label:15s}  {reg_days:4d} days  "
          f"strategy: {strat_ret:+6.2f}%  "
          f"B&H: {bnh_ret:+6.2f}%  "
          f"trades: {n_trades} ({reg_wins}/{n_trades} wins)")
    for t in reg_trades:
        reason = t.get("exit_reason", "?")
        pnl = t.get("pnl_pct", 0)
        print(f"    {t['entry_date']}  {reason:10s}  pnl={pnl:+6.2f}%")
    print()

print()

# --- overall report -----------------------------------------------------
print(f"  MA period:        {MA_PERIOD} days")
print(f"  Z entry:          {Z_ENTRY}")
print(f"  Z exit:           {Z_EXIT}")
print(f"  Max hold:         {MAX_HOLD_DAYS} days")
print()
print(f"  Initial capital:  Rs.{INITIAL_CAPITAL:,.0f}")
print(f"  Final equity:     Rs.{final_equity:,.2f}")
print(f"  Total return:     {total_return_pct:+.2f}%")
print(f"  Buy & hold:       {bnh_return:+.2f}%")
print(f"  vs benchmark:     {total_return_pct - bnh_return:+.2f}%")
print(f"  Number of trades: {len(trades)}")
if trades:
    winning_trades = [t for t in trades if t.get("pnl_pct", 0) > 0]
    losing_trades = [t for t in trades if t.get("pnl_pct", 0) <= 0]
    print(f"  Win rate:         {wins}/{len(trades)} = {wins/len(trades)*100:.1f}%")
    if winning_trades:
        avg_win = np.mean([t["pnl_pct"] for t in winning_trades])
        print(f"  Avg win:          {avg_win:+.2f}%")
    if losing_trades:
        avg_loss = np.mean([t["pnl_pct"] for t in losing_trades])
        print(f"  Avg loss:         {avg_loss:+.2f}%")
    profit_factor = (
        abs(sum(t["pnl_pct"] for t in winning_trades))
        / abs(sum(t["pnl_pct"] for t in losing_trades))
        if losing_trades and abs(sum(t["pnl_pct"] for t in losing_trades)) > 0
        else float("inf")
    )
    print(f"  Profit factor:    {profit_factor:.2f}")
    print(f"  Max drawdown:     {max_dd:.2f}%")
    print(f"  Days in market:   {exposure_days} / {len(equity_curve)} ({exposure_days/len(equity_curve)*100:.1f}%)")
    print()

    print("Sample trades:")
    for t in trades[:20]:
        d = t.get("entry_date", "?")
        pnl = t.get("pnl_pct", 0)
        reason = t.get("exit_reason", "?")
        print(f"  {d}  LONG  z={t.get('z_entry',0):+.2f}  pnl={pnl:+.2f}%  {reason}")

print()
if total_return_pct < 0:
    print("! VERDICT: Strategy LOST money in the test period.")
elif total_return_pct < bnh_return * 0.5:
    print("! VERDICT: Positive return but significantly UNDERPERFORMED buy-and-hold.")
elif total_return_pct < bnh_return:
    print("! VERDICT: Positive return but UNDERPERFORMS buy-and-hold.")
else:
    print("* VERDICT: Strategy BEAT buy-and-hold in the test period.")
print()
print("* Not validated for live trading -- research/scaffold use only.")
