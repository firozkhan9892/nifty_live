import datetime

from alpha.common.events import SignalAction, SignalEvent
from alpha.infrastructure.config.models import RiskConfig
from alpha.portfolio.models import Portfolio, Position, PositionStatus, Trade, TradeSide
from alpha.risk.rules import (
    ConsecutiveLossRule,
    CooldownRule,
    KillSwitchRule,
    MaxDailyLossRule,
    MaxDrawdownRule,
    MaxExposureRule,
    MaxOpenPositionsRule,
    MaxPositionSizeRule,
    MaxTradesPerDayRule,
    PerStrategyLimitRule,
    PerTradeRiskRule,
    RiskVerdict,
)


def _signal(
    quantity: int = 10,
    instrument: str = "NIFTY",
    price: float = 100.0,
    stop_loss: float = 95.0,
    strategy_id: str = "test_v1",
) -> SignalEvent:
    return SignalEvent(
        strategy_id=strategy_id,
        instrument=instrument,
        action=SignalAction.BUY,
        confidence=0.85,
        quantity=quantity,
        reason="Test",
        metadata={"current_price": price, "stop_loss": stop_loss},
    )


def _portfolio(initial_capital: float = 1_000_000.0) -> Portfolio:
    return Portfolio(initial_capital=initial_capital, cash=initial_capital)


class TestRiskVerdict:
    def test_pass_factory(self):
        v = RiskVerdict.pass_("test_rule")
        assert v.rule_name == "test_rule"
        assert v.approved is True
        assert v.reason == ""

    def test_fail_factory(self):
        v = RiskVerdict.fail("test_rule", "Something wrong")
        assert v.approved is False
        assert v.reason == "Something wrong"

    def test_fail_with_approved_quantity(self):
        v = RiskVerdict.fail("test_rule", "Too big", approved_quantity=5)
        assert v.approved_quantity == 5


class TestMaxPositionSizeRule:
    def test_approves_within_limit(self):
        config = RiskConfig(max_position_size_lots=100)
        rule = MaxPositionSizeRule(config)
        signal = _signal(quantity=50)
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_rejects_excessive(self):
        config = RiskConfig(max_position_size_lots=10)
        rule = MaxPositionSizeRule(config)
        signal = _signal(quantity=50)
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is False
        assert "exceeds max" in verdict.reason
        assert verdict.approved_quantity == 10


class TestMaxOpenPositionsRule:
    def test_approves_when_under_limit(self):
        config = RiskConfig(max_open_positions=5)
        rule = MaxOpenPositionsRule(config)
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_rejects_when_at_limit(self):
        config = RiskConfig(max_open_positions=2)
        rule = MaxOpenPositionsRule(config)
        portfolio = _portfolio()
        t = Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=1, price=100.0)
        pos1 = Position(instrument="NIFTY", side=TradeSide.BUY)
        pos1.add_trade(t)
        pos2 = Position(instrument="BANKNIFTY", side=TradeSide.BUY)
        pos2.add_trade(t)
        portfolio.add_position(pos1)
        portfolio.add_position(pos2)
        signal = _signal(instrument="FINNIFTY")
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is False
        assert "max" in verdict.reason

    def test_approves_addition_to_existing(self):
        config = RiskConfig(max_open_positions=2)
        rule = MaxOpenPositionsRule(config)
        portfolio = _portfolio()
        t = Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=1, price=100.0)
        pos1 = Position(instrument="NIFTY", side=TradeSide.BUY)
        pos1.add_trade(t)
        portfolio.add_position(pos1)
        signal = _signal(instrument="NIFTY")
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is True


class TestMaxExposureRule:
    def test_approves_within_exposure(self):
        config = RiskConfig(max_portfolio_exposure_pct=50.0)
        rule = MaxExposureRule(config)
        signal = _signal(quantity=10, price=1000.0)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is True

    def test_rejects_excessive_exposure(self):
        config = RiskConfig(max_portfolio_exposure_pct=10.0)
        rule = MaxExposureRule(config)
        signal = _signal(quantity=9999, price=10000.0)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is False
        assert "exposure" in verdict.reason

    def test_passes_when_no_price_in_metadata(self):
        config = RiskConfig(max_portfolio_exposure_pct=50.0)
        rule = MaxExposureRule(config)
        signal = SignalEvent(
            strategy_id="test",
            instrument="NIFTY",
            action=SignalAction.BUY,
            confidence=0.85,
            quantity=10,
            reason="Test",
            metadata={},
        )
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True


class TestMaxDailyLossRule:
    def test_approves_with_no_loss(self):
        config = RiskConfig(max_daily_loss_pct=3.0)
        rule = MaxDailyLossRule(config)
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_rejects_when_loss_exceeded(self):
        config = RiskConfig(max_daily_loss_pct=3.0)
        rule = MaxDailyLossRule(config)
        rule.record_realized_pnl(-50000.0)  # 5% loss on 1M
        signal = _signal()
        verdict = rule.check(signal, _portfolio(initial_capital=1_000_000.0))
        assert verdict.approved is False
        assert "Daily" in verdict.reason

    def test_resets_daily(self):
        config = RiskConfig(max_daily_loss_pct=3.0)
        rule = MaxDailyLossRule(config)
        rule.record_realized_pnl(-10000.0)
        # Simulate crossing date boundary
        rule._current_date = None
        signal = _signal()
        verdict = rule.check(signal, _portfolio(initial_capital=1_000_000.0))
        assert verdict.approved is True


class TestMaxDrawdownRule:
    def test_approves_when_no_drawdown(self):
        config = RiskConfig(max_drawdown_pct=20.0)
        rule = MaxDrawdownRule(config)
        signal = _signal()
        portfolio = _portfolio(initial_capital=1_000_000.0)
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is True

    def test_approves_when_drawdown_within_limit(self):
        config = RiskConfig(max_drawdown_pct=20.0)
        rule = MaxDrawdownRule(config)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        # Track peak
        signal = _signal()
        rule.check(signal, portfolio)
        # Drop but within limit
        portfolio.cash = 900000.0
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is True

    def test_rejects_when_drawdown_exceeded(self):
        config = RiskConfig(max_drawdown_pct=10.0)
        rule = MaxDrawdownRule(config)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        signal = _signal()
        rule.check(signal, portfolio)
        portfolio.cash = 500000.0
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is False
        assert "Drawdown" in verdict.reason

    def test_updates_peak_on_new_high(self):
        config = RiskConfig(max_drawdown_pct=20.0)
        rule = MaxDrawdownRule(config)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        # Peak at 1M
        rule.check(_signal(), portfolio)
        assert rule._peak_value == 1_000_000.0


class TestPerTradeRiskRule:
    def test_approves_within_risk_budget(self):
        config = RiskConfig(per_trade_risk_pct=1.0)
        rule = PerTradeRiskRule(config)
        signal = _signal(quantity=10, price=100.0, stop_loss=99.0)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is True

    def test_rejects_when_risk_exceeded(self):
        config = RiskConfig(per_trade_risk_pct=0.1)
        rule = PerTradeRiskRule(config)
        signal = _signal(quantity=1000, price=100.0, stop_loss=90.0)
        portfolio = _portfolio(initial_capital=1_000_000.0)
        verdict = rule.check(signal, portfolio)
        assert verdict.approved is False
        assert "risk" in verdict.reason

    def test_passes_when_no_stop_loss(self):
        config = RiskConfig(per_trade_risk_pct=1.0)
        rule = PerTradeRiskRule(config)
        signal = _signal(quantity=10, price=100.0, stop_loss=0.0)
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True


class TestCooldownRule:
    def test_approves_when_no_recent_loss(self):
        config = RiskConfig(cooldown_minutes=30)
        rule = CooldownRule(config)
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_rejects_during_cooldown(self):
        config = RiskConfig(cooldown_minutes=30)
        rule = CooldownRule(config)
        rule.record_loss()
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is False
        assert "Cooldown" in verdict.reason

    def test_approves_after_cooldown_expires(self):
        config = RiskConfig(cooldown_minutes=30)
        rule = CooldownRule(config)
        past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=60)
        rule.record_loss(timestamp=past)
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True


class TestKillSwitchRule:
    def test_approves_when_inactive(self):
        rule = KillSwitchRule()
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_rejects_when_active(self):
        rule = KillSwitchRule()
        rule.activate("Market crash")
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is False
        assert "Kill switch" in verdict.reason

    def test_deactivate_restores(self):
        rule = KillSwitchRule()
        rule.activate("Test")
        rule.deactivate()
        assert rule.is_active is False
        signal = _signal()
        verdict = rule.check(signal, _portfolio())
        assert verdict.approved is True

    def test_is_active_property(self):
        rule = KillSwitchRule()
        assert rule.is_active is False
        rule.activate()
        assert rule.is_active is True


class TestMaxTradesPerDayRule:
    def test_approves_when_under_daily_limit(self):
        config = RiskConfig(max_trades_per_day=50)
        rule = MaxTradesPerDayRule(config)
        verdict = rule.check(_signal(), _portfolio())
        assert verdict.approved is True

    def test_rejects_after_daily_cap_reached(self):
        config = RiskConfig(max_trades_per_day=2)
        rule = MaxTradesPerDayRule(config)
        rule.record_trade()
        rule.record_trade()
        verdict = rule.check(_signal(), _portfolio())
        assert verdict.approved is False
        assert "daily trade cap" in verdict.reason

    def test_resets_on_new_day(self):
        config = RiskConfig(max_trades_per_day=2)
        rule = MaxTradesPerDayRule(config)
        today = datetime.datetime(2024, 1, 1, 10, 0, tzinfo=datetime.timezone.utc)
        tomorrow = datetime.datetime(2024, 1, 2, 10, 0, tzinfo=datetime.timezone.utc)
        rule.record_trade(timestamp=today)
        rule.record_trade(timestamp=tomorrow)
        assert rule.trade_count == 1
        verdict = rule.check(_signal(), _portfolio())
        assert verdict.approved is True

    def test_record_trade_advances_count(self):
        config = RiskConfig(max_trades_per_day=10)
        rule = MaxTradesPerDayRule(config)
        rule.record_trade()
        assert rule.trade_count == 1
        rule.record_trade()
        assert rule.trade_count == 2

    def test_restore_rehydrates_state(self):
        config = RiskConfig(max_trades_per_day=5)
        rule = MaxTradesPerDayRule(config)
        rule.restore(
            current_date=datetime.date(2024, 1, 1),
            trades_today=3,
        )
        assert rule.trade_count == 3
        assert rule.current_date == datetime.date(2024, 1, 1)
        same_day = datetime.datetime(2024, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
        # three trades already recorded today, two more would exceed the cap of 5
        rule.record_trade(timestamp=same_day)
        rule.record_trade(timestamp=same_day)
        assert rule.check(_signal(), _portfolio()).approved is False


class TestConsecutiveLossRule:
    def test_approves_with_no_losses(self):
        config = RiskConfig(consecutive_loss_reduction=5)
        rule = ConsecutiveLossRule(config)
        assert rule.check(_signal(), _portfolio()).approved is True

    def test_approves_below_threshold(self):
        config = RiskConfig(consecutive_loss_reduction=5)
        rule = ConsecutiveLossRule(config)
        for _ in range(4):
            rule.record_trade_result(-100.0)
        assert rule.check(_signal(), _portfolio()).approved is True

    def test_rejects_at_threshold(self):
        config = RiskConfig(consecutive_loss_reduction=5)
        rule = ConsecutiveLossRule(config)
        for _ in range(5):
            rule.record_trade_result(-100.0)
        verdict = rule.check(_signal(), _portfolio())
        assert verdict.approved is False
        assert "consecutive" in verdict.reason

    def test_win_resets_streak(self):
        config = RiskConfig(consecutive_loss_reduction=3)
        rule = ConsecutiveLossRule(config)
        for _ in range(2):
            rule.record_trade_result(-100.0)
        rule.record_trade_result(500.0)
        assert rule.check(_signal(), _portfolio()).approved is True

    def test_breakeven_does_not_increase_streak(self):
        config = RiskConfig(consecutive_loss_reduction=2)
        rule = ConsecutiveLossRule(config)
        rule.record_trade_result(-100.0)
        rule.record_trade_result(0.0)
        assert rule.consecutive_losses == 0
        assert rule.check(_signal(), _portfolio()).approved is True

    def test_restore_rehydrates_state(self):
        config = RiskConfig(consecutive_loss_reduction=5)
        rule = ConsecutiveLossRule(config)
        rule.restore(consecutive_losses=5)
        assert rule.consecutive_losses == 5
        assert rule.check(_signal(), _portfolio()).approved is False


class TestPerStrategyLimitRule:
    @staticmethod
    def _portfolio_with(positions: list[Position]) -> Portfolio:
        port = _portfolio()
        for p in positions:
            port.add_position(p)
        return port

    def test_approves_when_under_per_strategy_limit(self):
        config = RiskConfig(per_strategy_max_open_positions=5)
        rule = PerStrategyLimitRule(config)
        positions = [Position(instrument="NIFTY", side=TradeSide.BUY, strategy_id="strat_a")]
        verdict = rule.check(_signal(strategy_id="strat_a"), self._portfolio_with(positions))
        assert verdict.approved is True

    def test_rejects_at_per_strategy_limit(self):
        config = RiskConfig(per_strategy_max_open_positions=1)
        rule = PerStrategyLimitRule(config)
        positions = [
            Position(instrument="NIFTY", side=TradeSide.BUY, strategy_id="strat_a"),
            Position(instrument="BANKNIFTY", side=TradeSide.BUY, strategy_id="strat_a"),
        ]
        verdict = rule.check(_signal(strategy_id="strat_a"), self._portfolio_with(positions))
        assert verdict.approved is False
        assert "strat_a" in verdict.reason

    def test_ignores_empty_strategy_id(self):
        config = RiskConfig(per_strategy_max_open_positions=1)
        rule = PerStrategyLimitRule(config)
        positions = [Position(instrument="NIFTY", side=TradeSide.BUY, strategy_id="")]
        verdict = rule.check(_signal(strategy_id=""), self._portfolio_with(positions))
        assert verdict.approved is True

    def test_counts_only_open_positions(self):
        config = RiskConfig(per_strategy_max_open_positions=2)
        rule = PerStrategyLimitRule(config)
        closed = Position(instrument="NIFTY", side=TradeSide.BUY, strategy_id="strat_a")
        closed.status = PositionStatus.CLOSED
        open_pos = Position(instrument="BANKNIFTY", side=TradeSide.BUY, strategy_id="strat_a")
        verdict = rule.check(
            _signal(strategy_id="strat_a"),
            self._portfolio_with([closed, open_pos]),
        )
        assert verdict.approved is True
