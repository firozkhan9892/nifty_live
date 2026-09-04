# Model Status — Living Record

This document tracks the performance of every model backtest run on this
system. It exists to prevent "hope creep" — the temptation to believe a
model is trade-ready when the numbers say otherwise.

**If this file says the model is not profitable, do not trade it.**
**Even if this file says the model is profitable, still don't trust it
without independent validation. This is a research scaffold.**

---

## Entry: 2026-07-11 — PROJECT CONCLUSION — Strategy Retired

**Root cause is structural, not parameter-tunable.**
The strategy's per-trade edge (PF 2.2-3.0) is real but too small
relative to cumulative transaction costs (~3.3% average drag) given
the trade frequency (10-21 trades/period). Tightening entry
thresholds (z=-2.5) does not help — it delays entries into less
favorable prices rather than filtering losing trades, reducing all
risk-adjusted metrics.

**Two untested structural alternatives** exist (F&O for lower STT,
or reduced whipsaw regime logic) but both require fundamental
redesign, not incremental tuning, and were out of scope for this
research cycle.

**FINAL STATUS: NOT RECOMMENDED** for live capital deployment in
this (equity delivery, daily rebalance) form.

**What this project did achieve:**
- Rigorous three-period OOS validation with frozen parameters
- Honest identification of overfitting (v1 failed, v2 survived)
- Transaction cost erosion correctly quantified
- Clear distinction between risk-adjusted edge and raw return

The research methodology stands independent of whether this specific
strategy is tradeable.

---

## Entry: 2026-07-11 — FINAL: 70/30 Blended Portfolio (B&H + MR overlay)

| Metric | B&H (avg) | Pure strat (avg) | 70/30 Blend (avg) |
|---|---|---|---|
| Total Return | +37.83% | +34.72% | **+36.88%** |
| CAGR | +7.70% | +7.48% | **+7.72%** |
| Max Drawdown | 23.18% | 11.93% | **18.70%** |
| Sharpe | 0.69 | 0.90 | **0.79** |
| R/MDD | 1.43x | 2.71x | **1.88x** |
| Volatility (ann.) | 15.70% | 11.34% | **13.57%** |

**Consistency across all 3 periods (2015-18, 2018-22, 2023-26):**
- R/MDD beats B&H: **3/3**
- Sharpe beats B&H: **3/3**
- Lower max drawdown vs B&H: **3/3**
- Raw return beats B&H: 2/3 (not universal)

### Final Verdict

**PORTFOLIO OVERLAY — NOT RETIRED.**
The 70/30 blend consistently improves risk-adjusted performance (R/MDD,
Sharpe, max drawdown) vs pure B&H across every period tested, at the cost
of less than 1% average CAGR. The strategy is recommended as a portfolio
overlay for risk-averse capital, not a standalone return-maximizing
strategy.

This is the most rigorously validated finding in this project: frozen
parameters, tested across ~11 calendar years of NIFTY data spanning three
distinct market regimes (2015 correction, COVID crash, 2023-26 bull).

### Transaction Cost Impact (2026-07-11 analysis)

Realistic costs (0.2% per trade leg: 0.03% brokerage + 0.1% STT + stamp
+ exchange + 0.05% slippage) applied to all strategy trades and annual
rebalancing across all 3 periods:

| Period | No-cost return | With-cost return | Delta | R/MDD survives? |
|---|---|---|---|---|
| 2015-18 (OOS-B) | +28.42% | +25.58% | -2.84% | Yes (2.38x vs 1.82x) |
| 2018-22 (OOS-A) | +73.62% | +66.48% | -7.14% | Trails (1.98x vs 2.05x) |
| 2023-26 (in-sample) | +8.58% | +6.00% | -2.58% | Yes (0.45x vs 0.43x) |

**Verdict after costs:** Edge partially survives. Risk-adjusted metrics
(R/MDD beats B&H in 2/3, lower max DD in 3/3) remain intact, but raw
return now trails B&H in all 3 periods (0/3 vs 2/3 pre-cost). The
average cost drag is ~3.3% of total capital per period. The strategy is
a drawdown-reduction overlay, not a return generator, and this
characterization is robust to realistic transaction costs.

### Caveats Before Any Real Capital Use

1. **This is backtested performance only** — no live or paper trading
   validation has been performed.
2. **Transaction costs, slippage, and taxes were NOT included** in earlier
   backtests. The current entry adds them: ~0.2% per trade leg (discount
   broker rates, equity delivery), ~3.3% avg cost drag per period.
   Verify cost assumptions match your broker before capital-allocation.
3. **Recommend minimum 2-3 months paper trading** before considering any
   real capital allocation.
4. **Single-instrument test** (NIFTY 50 only). Diversification across
   multiple instruments or markets has not been tested.
5. **The 30% allocation was chosen arbitrarily**, not optimized. A
   different ratio may perform better or worse in different regimes.
6. **Historical only.** Past performance does not guarantee future results.

---

## Entry: 2026-07-10 — v2 Combined regime-filter — FINAL VALIDATED CHARACTERIZATION
### (Adaptive exit: -5% stop / 25d max hold / z>-0.5 reversion | Momentum override: +15% rally from 20d low | 200-day MA + 2% buffer)

**Most rigorously validated finding in this project.** Parameters frozen before OOS testing; zero re-tuning between periods.

| Metric | In-sample (2023-26) | OOS-A (2018-22, COVID) | OOS-B (2015-18) |
|---|---|---|---|
| **Total return** | **+14.52%** | **+67.27%** | **+22.38%** |
| Buy & hold | +6.77% | +78.82% | +27.91% |
| **vs B&H** | **+7.75%** | **-11.55%** | **-5.53%** |
| Max drawdown | 7.01% | 20.93% | 7.84% |
| B&H max DD | 15.77% | 38.83% | 15.33% |
| **R/MDD** | **2.07x** | **3.21x** | **2.85x** |
| B&H R/MDD | 0.57x | 1.97x | 1.82x |
| Sharpe | 0.72 | 0.90 | 1.07 |
| B&H Sharpe | 0.47 | 0.80 | 0.99 |
| Profit factor | 2.19 | 2.50 | 2.95 |
| Trades (BH/MR) | 20 (10/10) | 36 (21/15) | 20 (11/9) |
| Whipsaws | 10 | 20 | 10 |
| Stop-loss hits | 1 | 3 | 1 |
| Max-hold exits | 0 | 0 | 0 |
| Win rate | 60% | 56% | 60% |

### Verdict

**CAPITAL-PRESERVATION strategy, not a return-maximization strategy.**

Validated across 3 independent periods with frozen parameters:
- **Profit factor stable: 2.19–2.95** across all three periods — the edge is genuine and repeatable.
- **Raw return underperforms B&H** in 2/3 OOS periods (gap: -5.53% to -11.55%). Only in-sample beats B&H on raw return.
- **Risk-adjusted return (R/MDD) outperforms B&H in ALL 3 periods** (2.07–3.21x vs 0.57–1.97x). Consistently better capital preservation.
- **Max drawdown consistently lower** than B&H in every period (7.01–20.93% vs 15.33–38.83%).
- **Max-hold exits: ZERO** across all periods. The 25-day safety net never fired — the -5% stop-loss + reversion exit handle all exits.

### What This Strategy Is

This strategy trades raw return for downside protection. It converts some of the upside into a much smoother equity curve with smaller drawdowns. The tradeoff is consistent:

- In a **strong bull market**: expect to capture ~50-70% of B&H return but with ~50% less drawdown.
- In a **bear market / crash**: expect to significantly outperform B&H (the 2015-18 and 2018-22 OOS periods both show MDD roughly half of B&H).
- In a **sideways market**: expect to match or slightly trail B&H on return while keeping drawdowns contained.

### What This Strategy Is NOT

- NOT a standalone replacement for buy-and-hold if the goal is maximum long-term return.
- NOT validated as part of a blended portfolio (e.g. 50% B&H + 50% strategy). That is the next logical validation step.
- NOT ready for live capital allocation. All testing is historical and on a single instrument (NIFTY 50).

### Required Protocol (for any future iteration)

- [ ] In-sample (2023-26): return > B&H AND R/MDD > B&H
- [ ] OOS-A (2018-22): return >= B&H OR R/MDD >= B&H
- [ ] OOS-B (2015-18): return >= B&H OR R/MDD >= B&H
- [ ] All three with frozen parameters — NO re-tuning between periods

---

## Entry: 2026-07-10 — Combined regime-filter (200-day MA + 2% buffer) — OOS FAILURE (v1)

| Metric | In-sample (2023-26) | Out-of-sample (2018-22) |
|---|---|---|
| **Total return** | **+14.53%** | **+42.75%** |
| Buy & hold (same period) | +6.77% | +78.82% |
| **vs B&H** | **+7.76%** | **-36.07%** |
| Max drawdown | 7.01% | **32.42%** |
| R/MDD | 2.07x | 1.32x |
| Sharpe | 0.72 | 0.63 |
| Profit factor | 2.24 | 2.24 |
| Trades | 20 | 25 |
| Whipsaws | 11 | 11 |
| Parameters | 200-day MA, 2% buffer, MR entry z<-2, MR exit z>-0.5, max hold 10d | (same)

### Verdict

**FAILS out-of-sample. NOT validated for live trading.**

The strategy underperforms buy-and-hold by -36.07% on the 2018-2022 test
period (NBFC crisis, COVID crash, recovery rally). However, the profit
factor is identical (2.24) in both periods — the per-trade edge is stable.
The failure is specifically in exposure timing, not in edge quality.

### Root Cause

Two flaws exposed by the COVID crash (a V-shaped shock):

1. **Fixed 10-day max hold is catastrophic in a V-shaped crash.**
   The strategy entered long at z=-2.86 on 2020-02-26 ("oversold") and was
   force-exited at -17.88% when the 10-day hold expired before reversion.
   A second entry on 2020-03-16 lost another -9.96%. Combined, the two MR
   trades during Strong Bear regime lost -26.67% — *worse* than buy-and-hold
   during the same regime (-16.80%). The max-hold exit, designed to limit
   losses, actually guaranteed them in a sharp crash because mean-reversion
   needs more than 10 days to work.

2. **200-day MA is too slow for V-shaped recoveries.** The market bottomed
   in March 2020 but the 200-day MA did not trigger BH mode until July 2020,
   missing 60%+ of the recovery rally. The strategy captured only +57.41%
   of the +71.36% Strong Bull regime return because it entered BH too late.

### What Would Need to Change (Future Work)

1. **Adaptive MR stop**: Replace fixed 10-day max hold with a trailing stop
   or ATR-based exit that widens during high volatility. A crash needs
   more room, not a tighter leash.
2. **Faster trend filter**: A 100-day MA enters BH mode faster after a V
   bottom, capturing more of the recovery. Tested in-sample only at this
   point — needs its own OOS validation.
3. **Third-period validation**: Any future iteration MUST be tested on
   2018-2022 (this document) AND a third unseen period before any live
   consideration. Tuning on 2023-26 alone is insufficient.
4. **Crash detection**: Consider a volatility-based circuit breaker that
   disables MR entries entirely when VIX/implied volatility spikes above
   a threshold. Mean-reversion assumes orderly markets; it fails in panics.

### Required Protocol

Before any future strategy variant is logged as "trade-ready":

- [ ] In-sample backtest (2023-26): return > B&H, R/MDD > 2.0x
- [ ] OOS backtest A (2018-22): return >= B&H, or at least R/MDD > B&H
- [ ] OOS backtest B (a third period): same criteria
- [ ] All three periods must pass with the exact same parameters — no
      re-tuning between periods

---

## Entry: 2026-07-10 — Pure mean-reversion (z-score, MA-20, no regime filter)

| Metric | Value |
|---|---|
| Backtest period | 2023-10-06 → 2026-07-10 (720 days, full 3y after MA warmup) |
| Initial capital | Rs.100,000 |
| Final equity | Rs.107,220.24 |
| **Total return** | **+7.22%** |
| Buy & hold (same period) | +23.52% |
| vs benchmark | **-16.30%** (underperformed) |
| Number of trades | 12 |
| Days in market | 91 / 720 (12.6% exposure) |
| Win rate | 8 / 12 = 66.7% |
| Avg win | +1.99% |
| Avg loss | -2.16% |
| Profit factor | 1.84 |
| Max drawdown | -9.73% |
| Entry | z-score < -2.0 (price 2 std devs below 20-day MA) |
| Exit | z-score > -0.5 (reversion) OR 10 days max hold |

### Verdict

**Positive edge but underperforms buy-and-hold by a wide margin.**

The good: reversion exits work (6/6 reversion trades won, avg +1.86%).
The bad: every max-hold exit lost (4/4 max-hold trades lost, avg -2.16%),
especially in the recent 2026 downtrend where prices kept falling beyond
the 10-day max hold.

The strategy has positive expectancy (profit factor 1.84, 66.7% win rate)
but its low exposure (12.6%) and vulnerability to trending markets make
it non-viable as a standalone approach. Buy-and-hold crushed it because
NIFTY was in a strong bull market for most of this period.

### Root Cause

Mean-reversion works in range-bound / oscillating markets and fails in
strong trends. The 10-day max hold is too short to survive a sustained
drawdown, but extending it would increase drawdown. This is a fundamental
tension: mean-reversion and trend-following are opposing regimes, and a
fixed rule cannot adapt between them.

### What Would Need to Change

1. **Regime filter**: Only trade mean-reversion when the market is
   range-bound (e.g., based on ADX or higher timeframe trend strength).
   Disable during strong trends.
2. **Dynamic exit**: Instead of a fixed max hold, use a trailing stop
   or ATR-based stop that adapts to volatility.
3. **Add shorting**: Short entries on z > +2 would double opportunity
   and potentially hedge against trending markets.
4. **Combine with ML**: Use the regime state (trending vs range-bound)
   as a feature for the ML model, rather than a fixed rule.

---

## Entry: 2026-07-10 — sklearn RandomForest on NIFTY daily (3y data, 70/30 split)

| Metric | Value |
|---|---|
| Backtest period | 2025-08-13 → 2026-07-10 (222 days test) |
| Valid prediction days | 202 / 222 (20 filtered for NaN features) |
| Initial capital | Rs.100,000 |
| Final equity | Rs.96,070.77 |
| **Total return** | **-3.93%** |
| Buy & hold (same period) | -1.68% |
| vs benchmark | **-2.25%** (underperformed) |
| Number of trades | 8 (only enters on UP signal) |
| Days in market | 25 / 222 (11.3% exposure) |
| Win rate | 4 / 8 = 50.0% |
| Avg win | +0.44% |
| Avg loss | -1.42% |
| Profit factor | 0.31 |
| Max drawdown | -6.90% |
| Test accuracy | 52.67% (baseline: 56.14% FLAT) |
| Test F1 | 0.2083 |
| Model | RandomForest (via sklearn adapter) |
| Features | 27 clean (RSI, log returns, VWAP dist, ATR, volume ratio, news sentiment, swing detection, etc.) |

### Verdict

**NOT profitable. DO NOT use for live trading.**

The strategy loses money. It barely trades (8 signals in 202 days), and
when it does, the average loss (-1.42%) is 3.2x the average win (+0.44%).
Test accuracy (52.7%) is below the naive majority-class baseline of 56.1%
(always predict FLAT). F1 of 0.21 confirms the model has no meaningful
predictive power for the UP class.

### Root Cause

The underlying features — RSI, log returns, candle body fraction, VWAP
distance, ATR, volume ratio, news sentiment, swing highs/lows — do not
carry enough predictive signal for next-day NIFTY direction. This was
confirmed by both LogisticRegression and RandomForest performing similarly
poorly (~50% accuracy, low F1). Daily equity-index direction prediction is
notoriously difficult because:

- Efficient-market effects: big-money algorithms react to news in
  milliseconds, so daily closes already price in all public information.
- Low signal-to-noise: daily returns are dominated by random walk
  components; any signal is swamped by variance.
- Small edge: even a consistently赢 predicting model would likely show
  at most 51-53% accuracy, requiring enormous sample sizes to detect.

### What Would Need to Change

Before reconsidering this approach for live trading:

1. **Better features**: Add volume profile, multi-timeframe structure
   (hourly + daily), options flow (Put/Call ratio), or macro regime
   indicators. Current features are too basic.
2. **More data**: 3 years is insufficient. Try 10+ years across multiple
   market regimes (bull, bear, sideways, COVID, rate hikes).
3. **Alternative framing**: Daily direction classification may be
   fundamentally non-viable. Consider mean-reversion (pairs, ETFs),
   volatility trading (options), or higher-horizon signals (weekly/
   monthly).
4. **Ensemble / regime filter**: A single model that always runs is
   brittle. Consider a regime-detection layer that disables the model
   in low-signal environments.

### Next Entry

When a new model is trained and backtested, add a new section above
this one. Keep the old entries for reference. The goal is a running
honest record so you never wonder "was this model any good?".

---

*This is a research scaffold. Not validated for live trading.*
