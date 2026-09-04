from __future__ import annotations

import math

from alpha.backtest.models import BacktestStatistics, EquityPoint, TradeRecord


def calculate_statistics(
    equity_curve: list[EquityPoint],
    trades: list[TradeRecord],
    initial_capital: float,
    total_bars: int,
    risk_free_rate: float = 0.05,
    bars_per_year: float = 252,
) -> BacktestStatistics:
    if not equity_curve or initial_capital <= 0:
        return BacktestStatistics(
            total_return=0.0,
            total_return_pct=0.0,
            cagr=0.0,
            annualized_volatility=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            calmar_ratio=0.0,
            max_drawdown=0.0,
            max_drawdown_pct=0.0,
            total_trades=0,
            winners=0,
            losers=0,
            win_rate=0.0,
            profit_factor=0.0,
            expectancy=0.0,
            avg_win=0.0,
            avg_loss=0.0,
            largest_win=0.0,
            largest_loss=0.0,
            consecutive_wins=0,
            consecutive_losses=0,
            avg_holding_bars=0.0,
            exposure_pct=0.0,
            avg_mae=0.0,
            avg_mfe=0.0,
            final_capital=initial_capital,
            total_commission=0.0,
        )

    final_equity = equity_curve[-1].equity
    total_return = (final_equity - initial_capital) / initial_capital

    total_bars_in_run = max(total_bars, len(equity_curve))
    years = max(total_bars_in_run / bars_per_year, 1e-10)

    if initial_capital > 0 and final_equity > 0:
        cagr = (final_equity / initial_capital) ** (1.0 / years) - 1.0
    else:
        cagr = 0.0

    returns = _compute_returns(equity_curve)
    daily_rf = risk_free_rate / bars_per_year
    excess_returns = [r - daily_rf for r in returns]

    mean_excess = sum(excess_returns) / len(excess_returns) if excess_returns else 0.0
    variance = sum((r - mean_excess) ** 2 for r in excess_returns) / len(excess_returns) if len(excess_returns) > 1 else 0.0
    annualized_vol = math.sqrt(variance * bars_per_year) if variance > 0 else 0.0

    sharpe = mean_excess / math.sqrt(variance) * math.sqrt(bars_per_year) if variance > 0 else 0.0

    downside_returns = [r for r in excess_returns if r < 0]
    if downside_returns:
        downside_var = sum(r ** 2 for r in downside_returns) / len(downside_returns)
        downside_vol = math.sqrt(downside_var * bars_per_year) if downside_var > 0 else 0.0
    else:
        downside_vol = 0.0
    sortino = mean_excess / downside_vol * math.sqrt(bars_per_year) if downside_vol > 0 else 0.0

    max_dd, max_dd_pct = _compute_max_drawdown(equity_curve)
    calmar = cagr / abs(max_dd_pct / 100.0) if abs(max_dd_pct) > 1e-10 else 0.0

    total_trades = len(trades)
    winners = [t for t in trades if t.pnl > 0]
    losers = [t for t in trades if t.pnl <= 0]
    num_winners = len(winners)
    num_losers = len(losers)
    win_rate = num_winners / total_trades if total_trades > 0 else 0.0

    gross_profit = sum(t.pnl for t in winners) if winners else 0.0
    gross_loss = abs(sum(t.pnl for t in losers)) if losers else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (gross_profit if gross_profit > 0 else 0.0)

    total_pnl = sum(t.pnl for t in trades)
    expectancy = total_pnl / total_trades if total_trades > 0 else 0.0

    avg_win = sum(t.pnl for t in winners) / num_winners if num_winners > 0 else 0.0
    avg_loss = sum(t.pnl for t in losers) / num_losers if num_losers > 0 else 0.0
    largest_win = max((t.pnl for t in winners), default=0.0)
    largest_loss = min((t.pnl for t in losers), default=0.0)

    max_consec_wins = 0
    max_consec_losses = 0
    curr_wins = 0
    curr_losses = 0
    for t in trades:
        if t.pnl > 0:
            curr_wins += 1
            curr_losses = 0
            max_consec_wins = max(max_consec_wins, curr_wins)
        else:
            curr_losses += 1
            curr_wins = 0
            max_consec_losses = max(max_consec_losses, curr_losses)

    avg_holding_bars = sum(t.holding_bars for t in trades) / total_trades if total_trades > 0 else 0.0

    bars_in_market = sum(t.holding_bars for t in trades)
    exposure_pct = min(bars_in_market / total_bars_in_run * 100.0, 100.0) if total_bars_in_run > 0 else 0.0

    avg_mae = sum(t.mae for t in trades) / total_trades if total_trades > 0 else 0.0
    avg_mfe = sum(t.mfe for t in trades) / total_trades if total_trades > 0 else 0.0

    total_commission = sum(t.commission for t in trades)

    return BacktestStatistics(
        total_return=round(total_return, 6),
        total_return_pct=round(total_return * 100, 4),
        cagr=round(cagr, 6),
        annualized_volatility=round(annualized_vol, 6),
        sharpe_ratio=round(sharpe, 4),
        sortino_ratio=round(sortino, 4),
        calmar_ratio=round(calmar, 4),
        max_drawdown=round(max_dd, 2),
        max_drawdown_pct=round(max_dd_pct, 4),
        total_trades=total_trades,
        winners=num_winners,
        losers=num_losers,
        win_rate=round(win_rate, 4),
        profit_factor=round(profit_factor, 4),
        expectancy=round(expectancy, 2),
        avg_win=round(avg_win, 2),
        avg_loss=round(avg_loss, 2),
        largest_win=round(largest_win, 2),
        largest_loss=round(largest_loss, 2),
        consecutive_wins=max_consec_wins,
        consecutive_losses=max_consec_losses,
        avg_holding_bars=round(avg_holding_bars, 2),
        exposure_pct=round(exposure_pct, 2),
        avg_mae=round(avg_mae, 2),
        avg_mfe=round(avg_mfe, 2),
        final_capital=round(final_equity, 2),
        total_commission=round(total_commission, 2),
    )


def _compute_returns(equity_curve: list[EquityPoint]) -> list[float]:
    if len(equity_curve) < 2:
        return []
    returns = []
    for i in range(1, len(equity_curve)):
        prev = equity_curve[i - 1].equity
        if prev > 0:
            returns.append((equity_curve[i].equity - prev) / prev)
        else:
            returns.append(0.0)
    return returns


def _compute_max_drawdown(equity_curve: list[EquityPoint]) -> tuple[float, float]:
    peak = float("-inf")
    max_dd = 0.0
    max_dd_pct = 0.0

    for pt in equity_curve:
        if pt.equity > peak:
            peak = pt.equity
        dd = peak - pt.equity
        if dd > max_dd:
            max_dd = dd
            max_dd_pct = (dd / peak * 100.0) if peak > 0 else 0.0

    return max_dd, max_dd_pct
