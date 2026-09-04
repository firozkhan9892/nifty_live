"""OOS-B: third unseen period using frozen v2 params.

Period: 2015-01-01 to 2018-01-01 (pre-dates both prior windows)
Params: frozen from v2 — NO changes allowed per Required Protocol.
"""

from __future__ import annotations

import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

SYMBOL_YC = "^NSEI"
INITIAL_CAPITAL = 100_000.0

# --- frozen params (identical to v2) ------------------------------------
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

START = "2015-01-01"
END = "2018-01-01"
LABEL = "OOS-B (2015-2018)"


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


def run_backtest(prices: np.ndarray, dates: list) -> dict:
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
        "label": LABEL,
        "n_days": n,
        "total_return": total_return,
        "bnh_return": bnh_ret,
        "max_dd": max_dd,
        "bnh_mdd": bnh_mdd,
        "r_mdd": r_mdd,
        "bnh_r_mdd": bnh_r_mdd,
        "sharpe": sharpe,
        "bnh_sharpe": bnh_sharpe,
        "profit_factor": profit_factor,
        "n_trades": len(trades),
        "bh_trades": bh_count,
        "mr_trades": mr_count,
        "wins": wins,
        "whipsaws": whipsaw_count,
        "stop_hits": stop_hits,
        "max_hold_exits": max_hold_exits,
        "final_equity": final_equity,
        "trades": trades,
    }


# ======================================================================
print("=" * 72)
print("OOS-B: THIRD UNSEEN PERIOD — FROZEN PARAMS")
print("=" * 72)
print(f"  Period:  {START} to {END}")
print(f"  Params:  stop={STOP_LOSS_PCT}% | max_hold={MAX_HOLD_DAYS}d |"
      f" momentum={MOMENTUM_THRESHOLD}%/{MOMENTUM_LOOKBACK}d | {TREND_MA}-MA")
print(f"  Rule:    NO changes allowed — testing whether v2 generalizes")
print()

raw = yf.download(SYMBOL_YC, start=START, end=END, interval="1d", auto_adjust=True)
cs = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
prices = cs.to_numpy(dtype=float)
dates = cs.index.to_pydatetime()

r = run_backtest(prices, dates)

print(f"  Data:    {r['n_days']} daily candles")
print(f"  Range:   {dates[0].date()} -> {dates[-1].date()}")
print(f"  Close:   {prices[0]:,.2f} -> {prices[-1]:,.2f}")
print()

print("-- Regime Breakdown (2015-2018) --")
print("  (regime detail requires re-exposing equity_curve from run_backtest)")
print()

# --- results ------------------------------------------------------------
vs_bh = r["total_return"] - r["bnh_return"]

print("-- RESULTS --")
print(f"  Total return:    {r['total_return']:+7.2f}%")
print(f"  Buy & hold:      {r['bnh_return']:+7.2f}%")
print(f"  vs B&H:          {vs_bh:+7.2f}%")
print(f"  Max drawdown:    {abs(r['max_dd']):7.2f}%")
print(f"  B&H max DD:      {abs(r['bnh_mdd']):7.2f}%")
print(f"  R/MDD:           {r['r_mdd']:7.2f}x")
print(f"  B&H R/MDD:       {r['bnh_r_mdd']:7.2f}x")
print(f"  Sharpe:          {r['sharpe']:7.2f}")
print(f"  B&H Sharpe:      {r['bnh_sharpe']:7.2f}")
print(f"  Profit factor:   {r['profit_factor']:7.2f}")
print(f"  Trades:          {r['n_trades']} ({r['bh_trades']} BH, {r['mr_trades']} MR)")
print(f"  Whipsaws:        {r['whipsaws']} (mode-change round trips)")
print(f"  Stop-loss hits:  {r['stop_hits']}")
print(f"  Max-hold exits:  {r['max_hold_exits']}")
print(f"  Win rate:        {r['wins']}/{r['n_trades']} = {r['wins']/r['n_trades']*100:.0f}%")
print(f"  Final equity:    Rs.{r['final_equity']:,.2f}")
print()

# --- all three periods side by side ------------------------------------
print("=" * 72)
print("THREE-PERIOD COMPARISON (frozen params)")
print("=" * 72)
print()

# Hard-code prior results (from v2 run output)
prior = [
    ("In-sample (2023-26)", 14.52, 6.77, 7.01, 2.07, 0.72, 2.19, 20, 10, 60),
    ("OOS-A (2018-22)",     67.27, 78.82, 20.93, 3.21, 0.90, 2.50, 36, 20, 56),
    ("OOS-B (2015-18)",     r["total_return"], r["bnh_return"], abs(r["max_dd"]),
     r["r_mdd"], r["sharpe"], r["profit_factor"], r["n_trades"], r["whipsaws"],
     r["wins"] / r["n_trades"] * 100 if r["n_trades"] > 0 else 0),
]

print(f"{'Period':22s} {'Return':>8s} {'B&H':>8s} {'vsB&H':>8s} {'MDD':>7s} {'R/MDD':>7s} {'Sharpe':>7s} {'PF':>6s} {'Trades':>7s} {'Whip':>5s} {'Win%':>5s}")
print("-" * 92)
for p in prior:
    name, ret, bnh, mdd, r_mdd, sh, pf, tr, wh, wp = p
    print(f"{name:22s} {ret:>+7.2f}% {bnh:>+7.2f}% {ret-bnh:>+7.2f}% {mdd:>6.2f}% {r_mdd:>6.2f}x {sh:>6.2f} {pf:>5.2f} {tr:>5d}   {wh:>3d} {wp:>4.0f}%")
print()

# --- verdict ------------------------------------------------------------
print("=" * 72)
print("VERDICT")
print("=" * 72)
print()

# OOS-B qualifiers per Required Protocol
pass_return = r["total_return"] >= r["bnh_return"]
pass_r_mdd = r["r_mdd"] >= r["bnh_r_mdd"]

print(f"  OOS-B (2015-2018): Return {r['total_return']:+.2f}% vs B&H {r['bnh_return']:+.2f}%")
if r["total_return"] < r["bnh_return"]:
    print(f"    Underperforms B&H by {abs(vs_bh):.2f}%")
else:
    print(f"    BEATS B&H by {vs_bh:.2f}%")
print(f"    R/MDD: {r['r_mdd']:.2f}x vs B&H {r['bnh_r_mdd']:.2f}x")
print(f"    Sharpe: {r['sharpe']:.2f} vs B&H {r['bnh_sharpe']:.2f}")
print()

print("  Required Protocol check:")
print(f"    [{'PASS' if pass_return else 'FAIL'}] Return >= B&H"
      f" ({r['total_return']:+.2f}% vs {r['bnh_return']:+.2f}%)")
print(f"    [{'PASS' if pass_r_mdd else 'FAIL'}] R/MDD >= B&H"
      f" ({r['r_mdd']:.2f}x vs {r['bnh_r_mdd']:.2f}x)")
print()

if pass_return and pass_r_mdd:
    print("  OOS-B PASSES both qualification criteria.")
elif pass_r_mdd:
    print("  OOS-B fails return but has better risk-adjusted metrics than B&H.")
else:
    print("  OOS-B fails both criteria — v2 does NOT generalize to this period.")

if pass_return and pass_r_mdd:
    print("  Combined with OOS-A being close on R/MDD (3.21x vs 1.97x),")
    print("  the strategy shows genuine out-of-sample robustness.")
else:
    print("  The strategy does NOT hold up across all three periods.")
    print("  Further iteration needed before any live consideration.")

print()
print("* Not validated for live trading — research/scaffold use only.")
print("* Parameters frozen at v2: -5% stop, 25d max hold, 15% momentum, 200-MA.")
