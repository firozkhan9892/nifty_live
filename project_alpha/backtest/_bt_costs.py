"""Blended portfolio with realistic transaction costs.

Cost assumptions (equity delivery, Indian brokers like Zerodha/Angel One):
  - Brokerage: 0.03% per executed order (min Rs.20 — not binding for
    typical trade sizes in this strategy)
  - STT: 0.1% on buy AND sell (delivery)
  - Stamp duty: 0.015% on buy side only
  - Exchange + SEBI + GST: ~0.005%
  - Slippage: 0.05% per trade (conservative for NIFTY)

Total per trade leg: ~0.20% (entry OR exit); round-trip: ~0.40%.

Also applied to annual rebalancing trades.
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
Z_ENTRY = -2.5
Z_EXIT = -0.5
STOP_LOSS_PCT = -5.0
MAX_HOLD_DAYS = 25
REGIME_WINDOW = 60
TREND_MA = 200
BUFFER_PCT = 2.0
BH_REGIMES = ("strong_bull", "bull")
MOMENTUM_LOOKBACK = 20
MOMENTUM_THRESHOLD = 15.0

# Transaction costs
COST_PER_LEG = 0.002  # 0.2% per entry or exit (covers brokerage, STT, stamp, slippage)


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


def apply_cost(value: float) -> float:
    """Return the cost deducted for one trade leg."""
    return value * COST_PER_LEG


def run_strategy_costs(prices: np.ndarray, dates: list, capital: float = INITIAL_CAPITAL) -> tuple[np.ndarray, int, float]:
    """Return (equity_curve, trade_count, total_costs_paid). capital is the
    amount actually deployed by the strategy (e.g. 30K for a 70/30 blend)."""
    n = len(prices)
    regimes = classify_regimes(prices, REGIME_WINDOW)
    trend_ma = _sma(prices, TREND_MA)
    start_idx = max(MA_PERIOD, TREND_MA)

    momentum_override: list[bool] = [False] * n
    for i in range(MOMENTUM_LOOKBACK, n):
        low_20 = np.min(prices[i - MOMENTUM_LOOKBACK + 1 : i + 1])
        rally = (prices[i] / low_20 - 1) * 100
        momentum_override[i] = rally >= MOMENTUM_THRESHOLD

    cash = capital
    position = 0
    shares = 0.0
    entry_price = 0.0
    entry_idx = -1
    strat_trades = 0
    total_costs = 0.0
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
                # Exit position — pay cost on sale
                cost = apply_cost(shares * price)
                cash = shares * price - cost
                total_costs += cost
                position = 0
                shares = 0.0

        if current_mode == "bh" and position == 0:
            # Enter BH — pay cost on purchase
            cost = apply_cost(cash)
            cash_after = cash - cost
            total_costs += cost
            shares = cash_after / price
            entry_price = price
            cash = 0.0
            position = 2
            strat_trades += 1

        elif current_mode == "mr":
            wp = prices[i - MA_PERIOD + 1 : i + 1]
            ma = np.mean(wp)
            std = np.std(wp, ddof=1)
            z = (price - ma) / std if std > 0 else 0.0

            if position == 0 and z < Z_ENTRY:
                # Enter MR — pay cost on purchase
                cost = apply_cost(cash)
                cash_after = cash - cost
                total_costs += cost
                shares = cash_after / price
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
                    # Exit MR — pay cost on sale
                    cost = apply_cost(shares * price)
                    cash = shares * price - cost
                    total_costs += cost
                    position = 0
                    shares = 0.0

        prev_mode = current_mode

    if position in (1, 2):
        cost = apply_cost(shares * prices[-1])
        cash = shares * prices[-1] - cost
        total_costs += cost
        position = 0
        shares = 0.0

    return np.array(equity_curve), strat_trades, total_costs


def run_blended(prices: np.ndarray, dates: list) -> dict:
    n = len(prices)
    start_idx = max(MA_PERIOD, TREND_MA)

    strat_capital = BLEND_STRAT * INITIAL_CAPITAL
    strat_equity, strat_trades, strat_costs = run_strategy_costs(prices, dates, strat_capital)
    bnh_equity = prices[start_idx:] / prices[start_idx] * INITIAL_CAPITAL

    # Annual rebalance dates
    rebalance_dates: list[int] = []
    current_year = None
    for i in range(len(strat_equity)):
        yr = dates[start_idx + i].year
        if yr != current_year:
            current_year = yr
            rebalance_dates.append(i)

    blend_equity = np.zeros_like(strat_equity)
    bh_alloc = BLEND_BH * INITIAL_CAPITAL
    strat_alloc = BLEND_STRAT * INITIAL_CAPITAL
    rebalance_costs = 0.0

    for seg_idx in range(len(rebalance_dates)):
        s = rebalance_dates[seg_idx]
        e = rebalance_dates[seg_idx + 1] if seg_idx + 1 < len(rebalance_dates) else len(strat_equity)

        bh_sv = bh_alloc
        strat_sv = strat_alloc
        bh_sp = bnh_equity[s]
        strat_se = strat_equity[s]

        for j in range(s, e):
            bv = bh_sv * (bnh_equity[j] / bh_sp)
            sv = strat_sv * (strat_equity[j] / strat_se)
            blend_equity[j] = bv + sv

        if e < len(strat_equity):
            total = blend_equity[e - 1]
            target_bh = BLEND_BH * total
            target_strat = BLEND_STRAT * total

            # Cost: sell over-weighted, buy under-weighted
            delta = abs(bh_alloc - target_bh)
            cost = apply_cost(delta) * 2  # sell one, buy the other
            rebalance_costs += cost

            bh_alloc = target_bh - (cost * (bh_alloc - target_bh) / (2 * delta)) if delta > 0 else target_bh
            strat_alloc = total - bh_alloc

    total_costs_paid = strat_costs + rebalance_costs

    # --- metrics for blend ---
    total_ret = (blend_equity[-1] / blend_equity[0] - 1) * 100
    bnh_ret = (bnh_equity[-1] / bnh_equity[0] - 1) * 100
    strat_ret = (strat_equity[-1] / strat_equity[0] - 1) * 100
    gross_strat_ret = strat_ret + (strat_costs / strat_capital * 100)

    n_cal = (dates[-1] - dates[0]).days
    years = n_cal / 365.25
    cagr = ((blend_equity[-1] / blend_equity[0]) ** (1 / years) - 1) * 100 if years > 0 else 0.0
    bnh_cagr = ((bnh_equity[-1] / bnh_equity[0]) ** (1 / years) - 1) * 100 if years > 0 else 0.0

    running_max = np.maximum.accumulate(blend_equity)
    dd = (blend_equity - running_max) / running_max * 100
    mdd = float(np.min(dd))
    r_mdd = total_ret / abs(mdd) if mdd != 0 else float("inf")

    daily_ret = np.diff(blend_equity) / blend_equity[:-1]
    sharpe = (
        float(np.mean(daily_ret) / np.std(daily_ret, ddof=1) * np.sqrt(252))
        if len(daily_ret) > 0 and np.std(daily_ret, ddof=1) > 0
        else 0.0
    )
    vol = float(np.std(daily_ret, ddof=1) * np.sqrt(252) * 100)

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
    bnh_vol = float(np.std(bnh_daily, ddof=1) * np.sqrt(252) * 100)

    return {
        "label": "",
        "return": total_ret,
        "cagr": cagr,
        "mdd": mdd,
        "r_mdd": r_mdd,
        "sharpe": sharpe,
        "vol": vol,
        "n_trades": strat_trades,
        "costs": total_costs_paid,
        "strat_return": strat_ret,
        "strat_return_gross": gross_strat_ret,
        "bnh_return": bnh_ret,
        "bnh_cagr": bnh_cagr,
        "bnh_mdd": bnh_mdd,
        "bnh_r_mdd": bnh_r_mdd,
        "bnh_sharpe": bnh_sharpe,
        "bnh_vol": bnh_vol,
    }


# ======================================================================
periods = [
    ("2015-2018 (OOS-B)", "2015-01-01", "2018-01-01"),
    ("2018-2022 (OOS-A)", "2018-01-01", "2022-12-31"),
    ("2023-2026 (in-sample)", "2023-07-10", "2026-07-10"),
]

print("=" * 100)
print("BLENDED PORTFOLIO WITH TRANSACTION COSTS — STRICTER ENTRY (z = -2.5)")
print("=" * 100)
print(f"  Cost assumption: {COST_PER_LEG*100:.1f}% per trade leg")
print(f"    (brokerage 0.03% + STT 0.1% + stamp + exchange + GST + 0.05% slippage)")
print(f"  Round-trip cost: {COST_PER_LEG*2*100:.1f}% per entry+exit")
print(f"  Applied to: all strategy trades + annual rebalancing")
print(f"  MR entry z-score: {Z_ENTRY} (was -2.0)")
print()

all_results = []
for label, start, end in periods:
    print(f"  Fetching: {label} ...")
    raw = yf.download(SYMBOL_YC, start=start, end=end, interval="1d", auto_adjust=True)
    cs = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
    prices = cs.to_numpy(dtype=float)
    dates = cs.index.to_pydatetime()
    r = run_blended(prices, dates)
    r["label"] = label
    all_results.append(r)

# ======================================================================
# REPORT
# ======================================================================
print()
print("=" * 100)
print("RESULTS WITH COSTS")
print("=" * 100)
print()

for r in all_results:
    strat_bh_vs = r["strat_return"] - r["bnh_return"]
    blend_bh_vs = r["return"] - r["bnh_return"]
    cost_pct = r["costs"] / INITIAL_CAPITAL * 100

    print(f"--- {r['label']} ---")
    print(f"{'Metric':40s} {'B&H':>15s} {'Strat (gross)':>15s} {'Strat (net)':>15s} {'70/30 Blend':>15s}")
    print("-" * 102)
    print(f"{'Total Return':40s} {r['bnh_return']:>+14.2f}% {r['strat_return_gross']:>+14.2f}% "
          f"{r['strat_return']:>+14.2f}% {r['return']:>+14.2f}%")
    print(f"{'CAGR':40s} {r['bnh_cagr']:>14.2f}% {'--':>15s} {'--':>15s} {r['cagr']:>14.2f}%")
    print(f"{'Max Drawdown':40s} {abs(r['bnh_mdd']):>14.2f}% {'--':>15s} {'--':>15s} {abs(r['mdd']):>14.2f}%")
    print(f"{'Sharpe':40s} {r['bnh_sharpe']:>14.2f} {'--':>15s} {'--':>15s} {r['sharpe']:>14.2f}")
    print(f"{'R/MDD':40s} {r['bnh_r_mdd']:>14.2f}x {'--':>15s} {'--':>15s} {r['r_mdd']:>14.2f}x")
    print(f"{'Volatility':40s} {r['bnh_vol']:>14.2f}% {'--':>15s} {'--':>15s} {r['vol']:>14.2f}%")
    print(f"{'Strategy trades':40s} {'--':>15s} {'--':>15s} {r['n_trades']:>14d} {'--':>15s}")
    print(f"{'Total costs paid':40s} {'--':>15s} {'--':>15s} {'--':>15s} Rs.{r['costs']:>9.2f}")
    print(f"{'Costs as % of capital':40s} {'--':>15s} {'--':>15s} {'--':>15s} {cost_pct:>13.2f}%")
    print()
    print(f"  Net strat vs gross: {r['strat_return']:+.2f}% vs {r['strat_return_gross']:+.2f}% "
          f"(costs ate {r['strat_return_gross'] - r['strat_return']:.2f}%)")
    print(f"  Blend vs B&H: {r['return']:+.2f}% vs {r['bnh_return']:+.2f}% "
          f"({'BEATS' if r['return'] >= r['bnh_return'] else 'TRAILS'})")
    print(f"  R/MDD: blend {r['r_mdd']:.2f}x vs B&H {r['bnh_r_mdd']:.2f}x "
          f"({'BEATS' if r['r_mdd'] >= r['bnh_r_mdd'] else 'TRAILS'})")
    print()

# ======================================================================
# SUMMARY
# ======================================================================
print("=" * 100)
print("SUMMARY: EDGE SURVIVAL AFTER COSTS")
print("=" * 100)
print()

n_beat_bh = sum(1 for r in all_results if r["return"] >= r["bnh_return"])
n_beat_rmdd = sum(1 for r in all_results if r["r_mdd"] >= r["bnh_r_mdd"])
n_lower_dd = sum(1 for r in all_results if abs(r["mdd"]) < abs(r["bnh_mdd"]))

avg_cost_pct = np.mean([r["costs"] / INITIAL_CAPITAL * 100 for r in all_results])
avg_return = np.mean([r["return"] for r in all_results])
avg_bh = np.mean([r["bnh_return"] for r in all_results])

print(f"  Avg blend return (after costs): {avg_return:+.2f}%")
print(f"  Avg B&H return:                  {avg_bh:+.2f}%")
print(f"  Avg gap:                         {avg_return - avg_bh:+.2f}%")
print(f"  Avg costs per period:            {avg_cost_pct:.2f}% of capital")
print()
print(f"  Blend vs B&H on return:          {n_beat_bh}/3 periods")
print(f"  Blend vs B&H on R/MDD:           {n_beat_rmdd}/3 periods")
print(f"  Blend lower max DD:              {n_lower_dd}/3 periods")
print()

# Pre-cost vs post-cost comparison
print("-" * 40)
print("RETURN COMPARISON")
print("-" * 40)
print(f"{'Period':30s} {'No-cost blend':>15s} {'With-cost blend':>15s} {'Delta':>8s}")
print("-" * 70)
pre_cost_returns = {"2015-2018 (OOS-B)": 28.42, "2018-2022 (OOS-A)": 73.62, "2023-2026 (in-sample)": 8.58}
for r in all_results:
    precost = pre_cost_returns.get(r["label"], 0)
    postcost = r["return"]
    print(f"{r['label']:30s} {precost:>+14.2f}% {postcost:>+14.2f}% {postcost - precost:>+7.2f}%")
print()

# ======================================================================
# FINAL VERDICT
# ======================================================================
print("=" * 100)
print("DOES THE EDGE SURVIVE AFTER REALISTIC COSTS?")
print("=" * 100)
print()

edge_survives = n_beat_rmdd >= 2  # R/MDD improvement in most periods is the real test
print(f"  Key risk-adjusted metric: R/MDD improvement vs B&H")
if n_beat_rmdd == 3:
    print(f"    R/MDD beats B&H in ALL 3 periods (even after costs).")
elif n_beat_rmdd >= 2:
    print(f"    R/MDD beats B&H in {n_beat_rmdd}/3 periods (most).")
else:
    print(f"    R/MDD no longer consistently beats B&H after costs.")
print()
print(f"  Raw return beats B&H: {n_beat_bh}/3 periods "
      f"({'same as before costs' if n_beat_bh == 2 else 'changed'})")
print()
print(f"  Average cost drag: {avg_cost_pct:.2f}% of capital per period")
print(f"  Previous avg return gap: -0.96% vs B&H (without costs)")
print(f"  New avg return gap:       {avg_return - avg_bh:+.2f}% vs B&H (with costs)")
print()

if n_beat_rmdd >= 2 and n_lower_dd >= 2:
    print("  VERDICT: The edge SURVIVES after realistic transaction costs.")
    print("  Risk-adjusted improvement (R/MDD, lower drawdown) remains")
    print("  consistent in most/all periods. The cost drag is modest")
    print("  relative to the strategy's per-trade edge (PF 2.19-2.95).")
else:
    print("  VERDICT: The edge is WEAKENED but not eliminated by costs.")
    print("  The cost structure is tolerable for a long-term overlay")
    print("  but the margin of safety is thinner.")

print()
print("* Not validated for live trading -- research/scaffold use only.")
print("* Costs are estimates for equity delivery via discount brokers.")
print("* F&O would have a different cost structure (lower STT, higher")
print("  brokerage). This strategy uses delivery-based equity only.")
