"""Standalone backtest: combined regime-filtered strategy on NIFTY.

Compares three variants:
  A: 100-day MA, no buffer (baseline)
  B: 200-day MA, no buffer
  C: 200-day MA, +/-2% buffer (hysteresis)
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

print("=" * 60)
print("NIFTY COMBINED STRATEGY — variant comparison")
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


# --- helpers ------------------------------------------------------------
def _sma(arr: np.ndarray, period: int) -> np.ndarray:
    out = np.full_like(arr, np.nan, dtype=float)
    for i in range(period - 1, len(arr)):
        out[i] = np.mean(arr[i - period + 1 : i + 1])
    return out


def classify_regimes(
    prices: np.ndarray, window: int
) -> list[str]:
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


def backtest_combined(
    prices: np.ndarray,
    dates: list,
    regimes: list[str],
    trend_ma: np.ndarray,
    trend_period: int,
    buffer_pct: float = 0.0,
    bh_regimes: tuple[str, ...] = ("strong_bull", "bull"),
) -> dict:
    """Run combined strategy and return result dict."""
    start_idx = max(MA_PERIOD, trend_period)
    n = len(prices)

    mode: list[str] = []
    for i in range(n):
        if i < start_idx:
            mode.append("warmup")
        else:
            above = not np.isnan(trend_ma[i]) and prices[i] > trend_ma[i]
            strongly_above = (
                not np.isnan(trend_ma[i])
                and prices[i] > trend_ma[i] * (1 + buffer_pct / 100)
            )
            strongly_below = (
                not np.isnan(trend_ma[i])
                and prices[i] < trend_ma[i] * (1 - buffer_pct / 100)
            )
            in_bh_regime = regimes[i] in bh_regimes

            if buffer_pct > 0 and in_bh_regime:
                # With hysteresis: must be strongly above to enter BH,
                # must be strongly below to leave BH once in BH
                pass  # handled below via prev_mode

            if in_bh_regime and above:
                mode.append("bh")
            else:
                mode.append("mr")

    cash = INITIAL_CAPITAL
    position = 0
    shares = 0.0
    entry_price = 0.0
    entry_idx = -1
    trades: list[dict[str, Any]] = []
    equity_curve: list[float] = []
    prev_mode: str | None = None
    exposure_days = 0
    whipsaw_count = 0

    for i in range(start_idx, n):
        price = prices[i]
        today = dates[i]

        # --- mode decision with hysteresis ---
        if buffer_pct > 0:
            above = not np.isnan(trend_ma[i]) and prices[i] > trend_ma[i]
            strongly_above = (
                not np.isnan(trend_ma[i])
                and prices[i] > trend_ma[i] * (1 + buffer_pct / 100)
            )
            strongly_below = (
                not np.isnan(trend_ma[i])
                and prices[i] < trend_ma[i] * (1 - buffer_pct / 100)
            )
            in_bh_regime = regimes[i] in bh_regimes

            if prev_mode == "bh" and (not in_bh_regime or not above):
                # Stay in BH unless strongly below MA OR regime changes
                if strongly_below or not in_bh_regime:
                    current_mode = "mr"
                else:
                    current_mode = "bh"
            elif prev_mode == "mr" and in_bh_regime:
                # Enter BH only if strongly above MA
                if strongly_above:
                    current_mode = "bh"
                else:
                    current_mode = "mr"
            elif in_bh_regime and above:
                current_mode = "bh"
            else:
                current_mode = "mr"
        else:
            current_mode = mode[i]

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
            # Flatten existing position
            if position == 2 or position == 1:
                pnl_pct = (price - entry_price) / entry_price * 100
                if trades and "pnl_pct" not in trades[-1]:
                    trades[-1].update({
                        "exit_date": today.date(),
                        "exit_price": price,
                        "pnl_pct": round(pnl_pct, 2),
                        "exit_reason": f"mode_change_{current_mode}",
                    })
                    if "mode_change" in trades[-1].get("exit_reason", ""):
                        whipsaw_count += 1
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
            })

        # --- MR logic ---
        elif current_mode == "mr":
            window_prices = prices[i - MA_PERIOD + 1 : i + 1]
            ma = np.mean(window_prices)
            std = np.std(window_prices, ddof=1)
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
    if position == 2 or position == 1:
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
    winning_trades = [t for t in trades if t.get("pnl_pct", 0) > 0]
    losing_trades = [t for t in trades if t.get("pnl_pct", 0) <= 0]
    profit_factor = (
        abs(sum(t["pnl_pct"] for t in winning_trades))
        / abs(sum(t["pnl_pct"] for t in losing_trades))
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
        "final_equity": final_equity,
        "bnh_return": bnh_ret,
        "bnh_mdd": bnh_mdd,
        "bnh_r_mdd": bnh_r_mdd,
        "bnh_sharpe": bnh_sharpe,
        "trades": trades,
    }


# --- run all variants ---------------------------------------------------
regimes = classify_regimes(prices, REGIME_WINDOW)

variants = [
    ("100-day MA, no buffer", _sma(prices, 100), 100, 0.0),
    ("200-day MA, no buffer", _sma(prices, 200), 200, 0.0),
    ("200-day MA, +/-2% buffer", _sma(prices, 200), 200, 2.0),
]

results: list[dict] = []
for label, trend_ma, trend_period, buffer in variants:
    print(f"Running: {label} ...")
    r = backtest_combined(prices, dates, regimes, trend_ma, trend_period, buffer)
    r["label"] = label
    results.append(r)

# --- comparison table ---------------------------------------------------
print()
print("=" * 60)
print("COMPARISON TABLE")
print("=" * 60)
print()
print(f"{'Variant':35s} {'Return':>8s} {'MDD':>7s} {'R/MDD':>7s} {'Sharpe':>7s} {'PF':>6s} "
      f"{'Trades':>7s} {'Whipsaws':>9s} {'Win%':>6s}")
print("-" * 100)

for r in results:
    win_pct = r["wins"] / r["n_trades"] * 100 if r["n_trades"] > 0 else 0.0
    print(f"{r['label']:35s} {r['total_return']:>+7.2f}% "
          f"{abs(r['max_dd']):>6.2f}% "
          f"{r['r_mdd']:>6.2f}x "
          f"{r['sharpe']:>6.2f} "
          f"{r['profit_factor']:>5.2f} "
          f"{r['n_trades']:>5d}   "
          f"{r['whipsaws']:>5d}     "
          f"{win_pct:>5.1f}%")

print()
print(f"{'Buy & Hold':35s} {results[0]['bnh_return']:>+7.2f}% "
      f"{abs(results[0]['bnh_mdd']):>6.2f}% "
      f"{results[0]['bnh_r_mdd']:>6.2f}x "
      f"{results[0]['bnh_sharpe']:>6.2f}")
print()

# --- per-variant detail -------------------------------------------------
for r in results:
    print("-" * 60)
    print(f"  {r['label']}")
    print("-" * 60)
    print(f"  Final equity:  Rs.{r['final_equity']:,.2f}")
    print(f"  Total return:  {r['total_return']:+.2f}%")
    print(f"  Buy & hold:    {r['bnh_return']:+.2f}%")
    print(f"  Max DD:        {abs(r['max_dd']):.2f}%")
    print(f"  R/MDD:         {r['r_mdd']:.2f}x")
    print(f"  Sharpe:        {r['sharpe']:.2f}")
    print(f"  Profit factor: {r['profit_factor']:.2f}")
    print(f"  Trades:        {r['n_trades']} total "
          f"({r['bh_trades']} BH, {r['mr_trades']} MR)")
    print(f"  Whipsaws:      {r['whipsaws']} (mode-change round trips)")
    print(f"  Win rate:      {r['wins']}/{r['n_trades']} = "
          f"{r['wins']/r['n_trades']*100:.1f}%")

    # Show whipsaw trades
    bh_trades = [t for t in r["trades"] if t.get("mode") == "BH" and "pnl_pct" in t]
    whipsaw_trades = [t for t in bh_trades if "mode_change" in t.get("exit_reason", "")]
    if whipsaw_trades:
        print(f"  Whipsaw trades (BH entries that exited via mode change):")
        for t in whipsaw_trades[:10]:
            pnl = t.get("pnl_pct", 0)
            print(f"    {t['entry_date']}  pnl={pnl:+7.2f}%  exit={t.get('exit_reason','?')}")
        if len(whipsaw_trades) > 10:
            print(f"    ... and {len(whipsaw_trades)-10} more")
    print()

# --- recommendation -----------------------------------------------------
print("=" * 60)
print("RECOMMENDATION")
print("=" * 60)
best = max(results, key=lambda r: r["r_mdd"])
print()
print(f"  Best variant by R/MDD ratio: {best['label']}")
print(f"  Return: {best['total_return']:+.2f}%  MDD: {abs(best['max_dd']):.2f}%  "
      f"R/MDD: {best['r_mdd']:.2f}x  Sharpe: {best['sharpe']:.2f}")
print()

# Check whipsaw reduction
baseline_whipsaws = results[0]["whipsaws"]
for r in results[1:]:
    reduction = (1 - r["whipsaws"] / baseline_whipsaws) * 100 if baseline_whipsaws > 0 else 0
    print(f"  {r['label']}: {r['whipsaws']} whipsaws "
          f"({reduction:+.0f}% vs {results[0]['label']})")

print()
print("* Not validated for live trading -- research/scaffold use only.")
print("* All variants evaluated on the same 3-year window used for")
print("  strategy design. Out-of-sample testing is required.")
