"""P0-8: independent kill switches, DAILY_LOSS_KILL auto-activation, alerting,
deliberate recovery, and restart persistence."""

import datetime

import pytest

from alpha.common.events import (
    KillSeverity,
    KillSwitchEvent,
    RiskDecision,
    SignalAction,
    SignalEvent,
)
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.state.snapshot import RiskState
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import KILL_SWITCH_RESET_TOKEN, RiskEngine
from alpha.risk.exceptions import KillSwitchActiveError
from alpha.risk.rules import KillSwitchDomain


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def config():
    return AlphaConfig()


@pytest.fixture
def portfolio_service(event_bus, audit_logger, config):
    return PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


@pytest.fixture
def engine(portfolio_service, config, event_bus, audit_logger):
    return RiskEngine(
        portfolio_service=portfolio_service,
        config=config,
        event_bus=event_bus,
        audit_logger=audit_logger,
        run_id="test-run",
    )


def _signal(quantity: int = 1) -> SignalEvent:
    return SignalEvent(
        strategy_id="trend_v1",
        instrument="NIFTY",
        action=SignalAction.BUY,
        confidence=0.85,
        quantity=quantity,
        reason="Test signal",
        metadata={},
    )


class TestIndependentKillSwitches:
    def test_domains_trip_and_clear_independently(self, engine):
        engine.activate_kill_switch(reason="Broker outage", components=[KillSwitchDomain.BROKER])
        assert engine.kill_switch_active
        assert engine.active_kill_switches == {KillSwitchDomain.BROKER}
        assert KillSwitchDomain.STRATEGY not in engine.active_kill_switches

        engine.activate_kill_switch(reason="Data stale", components=[KillSwitchDomain.MARKET_DATA])
        assert engine.active_kill_switches == {
            KillSwitchDomain.BROKER,
            KillSwitchDomain.MARKET_DATA,
        }

        engine.deactivate_kill_switch(
            confirmation=KILL_SWITCH_RESET_TOKEN, components=[KillSwitchDomain.BROKER]
        )
        assert engine.active_kill_switches == {KillSwitchDomain.MARKET_DATA}
        assert engine.kill_switch_active

        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN)
        assert not engine.kill_switch_active
        assert engine.active_kill_switches == set()

    def test_default_activation_is_whole_system(self, engine):
        engine.activate_kill_switch(reason="Manual halt")
        assert KillSwitchDomain.MANUAL in engine.active_kill_switches
        assert engine.kill_switch_reason != ""

    def test_unknown_domain_rejected(self, engine):
        with pytest.raises(KillSwitchActiveError):
            engine.activate_kill_switch(reason="Typo", components=["bogus"])
        assert not engine.kill_switch_active

    def test_unknown_domain_rejected_on_deactivate(self, engine):
        engine.activate_kill_switch(reason="Test", components=[KillSwitchDomain.BROKER])
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(
                confirmation=KILL_SWITCH_RESET_TOKEN, components=["bogus"]
            )
        assert KillSwitchDomain.BROKER in engine.active_kill_switches


class TestDeliberateRecovery:
    def test_deactivation_requires_confirmation_token(self, engine):
        engine.activate_kill_switch(reason="Manual halt")
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch()
        assert engine.kill_switch_active

    def test_wrong_token_refused(self, engine):
        engine.activate_kill_switch(reason="Manual halt")
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(confirmation="WRONG_TOKEN")
        assert engine.kill_switch_active

    def test_correct_token_lifts_switch(self, engine):
        engine.activate_kill_switch(reason="Manual halt")
        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN, reason="Investigated")
        assert not engine.kill_switch_active

    def test_deactivate_when_already_clear_is_noop(self, engine):
        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN)
        assert not engine.kill_switch_active

    def test_kill_blocks_signals_until_lifted(self, engine):
        engine.activate_kill_switch(reason="Manual halt")
        assert engine.evaluate(_signal()).decision == RiskDecision.REJECTED
        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN)
        assert engine.evaluate(_signal()).decision == RiskDecision.APPROVED


class TestDailyLossAutoKill:
    def test_daily_loss_breach_auto_activates_kill(self, engine):
        engine.record_trade_result(-50000.0)  # 5% > 3% limit on 1M capital
        assert engine.kill_switch_active
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches
        assert "DAILY_LOSS_KILL" in engine.kill_switch_reason

    def test_daily_loss_within_limit_no_kill(self, engine):
        engine.record_trade_result(-20000.0)  # 2% < 3% limit
        assert not engine.kill_switch_active

    def test_daily_loss_kill_latches_after_pnl_recovers(self, engine):
        engine.record_trade_result(-50000.0)
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches
        engine.record_trade_result(60000.0)  # PnL recovers above limit
        assert engine.kill_switch_active
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches

    def test_daily_loss_kill_cannot_be_cleared_while_breached(self, engine):
        engine.record_trade_result(-50000.0)
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(
                confirmation=KILL_SWITCH_RESET_TOKEN, components=[KillSwitchDomain.DAILY_LOSS]
            )
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches

    def test_daily_loss_kill_clearable_after_recovery(self, engine):
        engine.record_trade_result(-50000.0)
        engine.record_trade_result(60000.0)
        engine.deactivate_kill_switch(
            confirmation=KILL_SWITCH_RESET_TOKEN, components=[KillSwitchDomain.DAILY_LOSS]
        )
        assert not engine.kill_switch_active

    def test_other_domain_clearable_while_daily_loss_breached(self, engine):
        engine.record_trade_result(-50000.0)
        engine.activate_kill_switch(reason="Broker outage", components=[KillSwitchDomain.BROKER])
        engine.deactivate_kill_switch(
            confirmation=KILL_SWITCH_RESET_TOKEN, components=[KillSwitchDomain.BROKER]
        )
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches


class TestKillSwitchAlerting:
    def test_activation_fires_alert_callback(self, engine):
        received = []

        def handler(event):
            received.append(event)

        engine.on_alert = handler
        engine.activate_kill_switch(
            reason="Emergency halt",
            severity=KillSeverity.CRITICAL,
            components=[KillSwitchDomain.MANUAL],
        )
        assert len(received) == 1
        assert isinstance(received[0], KillSwitchEvent)
        assert received[0].reason == "Emergency halt"
        assert received[0].severity == KillSeverity.CRITICAL
        assert KillSwitchDomain.MANUAL in received[0].affected_components

    def test_alert_failure_does_not_break_kill(self, engine):
        def handler(event):
            raise RuntimeError("notifier down")

        engine.on_alert = handler
        engine.activate_kill_switch(reason="Emergency halt")
        assert engine.kill_switch_active

    def test_alert_callback_is_optional(self, engine):
        engine.activate_kill_switch(reason="Emergency halt")
        assert engine.kill_switch_active

    def test_alert_handler_disabled_notifier_sends_nothing(self, engine):
        from alpha.cli.bootstrap import _kill_switch_alert_handler

        class _DisabledNotifier:
            enabled = False

            def send_message(self, text: str) -> bool:
                raise AssertionError("send_message must not be called when disabled")

        engine.on_alert = _kill_switch_alert_handler(_DisabledNotifier())
        engine.activate_kill_switch(reason="Emergency halt")
        assert engine.kill_switch_active

    def test_alert_handler_enabled_notifier_formats_and_sends(self, engine):
        from alpha.cli.bootstrap import _kill_switch_alert_handler

        sent = []

        class _EnabledNotifier:
            enabled = True

            def send_message(self, text: str) -> bool:
                sent.append(text)
                return True

        engine.on_alert = _kill_switch_alert_handler(_EnabledNotifier())
        engine.activate_kill_switch(
            reason="Broker outage",
            severity=KillSeverity.CRITICAL,
            components=[KillSwitchDomain.BROKER],
        )
        assert len(sent) == 1
        assert "KILL SWITCH ACTIVATED" in sent[0]
        assert "Broker outage" in sent[0]
        assert KillSwitchDomain.BROKER in sent[0]


class TestKillSwitchRestart:
    def test_survivor_restart_restores_switches(
        self, engine, portfolio_service, config, event_bus, audit_logger
    ):
        engine.activate_kill_switch(reason="Broker outage", components=[KillSwitchDomain.BROKER])
        state = engine.export_state()

        restarted = RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            run_id="restarted-run",
        )
        restarted.load_state(state)
        assert restarted.kill_switch_active
        assert restarted.active_kill_switches == {KillSwitchDomain.BROKER}
        assert "Broker outage" in restarted.kill_switch_reason

    def test_restart_with_breach_auto_kills(self, engine):
        state = RiskState(
            kill_switch_active=False,
            kill_switch_reason="",
            kill_switches={},
            daily_realized_pnl=-50000.0,
            daily_loss_date=datetime.date.today(),
        )
        engine.load_state(state)
        assert engine.kill_switch_active
        assert KillSwitchDomain.DAILY_LOSS in engine.active_kill_switches

    def test_restart_clear_stays_clear(self, engine):
        state = RiskState(
            kill_switch_active=False,
            kill_switch_reason="",
            kill_switches={},
            daily_realized_pnl=0.0,
        )
        engine.load_state(state)
        assert not engine.kill_switch_active
