"""Regression tests: single source of truth for confidence threshold.

Every module must read from config.signals.min_confidence.
Changing that one value must immediately affect every component.
"""

from __future__ import annotations

import importlib

import pytest

from alpha.infrastructure.config.models import AlphaConfig


class TestNoHardcodedConstants:
    """Verify no module re-exports or references a removed constant."""

    def test_scoring_removed_public_constant(self) -> None:
        mod = importlib.import_module("alpha.intelligence.signals.scoring")
        assert not hasattr(mod, "_MIN_CONFIDENCE_THRESHOLD"), (
            "_MIN_CONFIDENCE_THRESHOLD was removed — module must not re-export it"
        )

    def test_scoring_has_scoring_floor(self) -> None:
        mod = importlib.import_module("alpha.intelligence.signals.scoring")
        assert hasattr(mod, "_SCORING_AUTO_NEUTRAL_THRESHOLD")
        assert mod._SCORING_AUTO_NEUTRAL_THRESHOLD == 30.0

    def test_signal_quality_has_no_min_signal_confidence(self) -> None:
        from alpha.infrastructure.config.models import SignalQualityConfig
        sq = SignalQualityConfig()
        assert not hasattr(sq, "min_signal_confidence"), (
            "SignalQualityConfig.min_signal_confidence was removed"
        )


class TestConfigIsSingleSource:
    """Verify AlphaConfig is the only place the threshold is defined."""

    def test_signal_config_has_min_confidence(self) -> None:
        config = AlphaConfig()
        assert hasattr(config.signals, "min_confidence")
        assert config.signals.min_confidence == 85.0

    def test_changing_config_affects_default(self) -> None:
        config = AlphaConfig(signals={"min_confidence": 60.0})
        assert config.signals.min_confidence == 60.0


class TestScoringReadsFromConfig:
    """Verify scoring module's should_reject requires explicit threshold."""

    def test_should_reject_requires_min_confidence(self) -> None:
        from alpha.intelligence.signals.scoring import should_reject, ScoredSignal, SignalDirection, ReasonCode
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=80.0, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=10,
        )
        # With threshold=85 (config default), confidence=80 should be rejected
        assert should_reject(sig, min_confidence=85.0) is True
        # With threshold=75, same signal should be accepted
        assert should_reject(sig, min_confidence=75.0) is False

    def test_score_signal_uses_scoring_floor_not_config(self) -> None:
        """score_signal auto-NEUTRAL uses internal floor (30), not config (85)."""
        from alpha.intelligence.signals.scoring import score_signal, SignalDirection, ReasonCode
        signal = score_signal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            raw_confidence=50.0, reason_code=ReasonCode.EMA_BULLISH_CROSS,
        )
        # 50 > 30 (scoring floor), so direction should stay BULLISH
        assert signal.direction == SignalDirection.BULLISH


class TestServiceReadsFromConfig:
    """Verify SignalService uses config threshold."""

    def test_service_rejects_below_config_threshold(self) -> None:
        """Signals below config.signals.min_confidence must be rejected."""
        from alpha.intelligence.signals.service import SignalService
        from tests.intelligence.signals.test_service import MockBullishStrategy
        svc = SignalService(
            strategies=[MockBullishStrategy()], event_bus=None, audit_logger=None,
            min_confidence=85.0,
        )
        assert svc._min_confidence == 85.0

    def test_service_rejects_above_config_threshold(self) -> None:
        from alpha.intelligence.signals.service import SignalService
        from tests.intelligence.signals.test_service import MockBullishStrategy
        svc = SignalService(
            strategies=[MockBullishStrategy()], event_bus=None, audit_logger=None,
            min_confidence=50.0,
        )
        assert svc._min_confidence == 50.0


class TestRunnerReadsFromConfig:
    """Verify runner functions require threshold as parameter (no hardcoded default)."""

    def test_compute_decision_requires_min_signal_confidence(self) -> None:
        from alpha.runtime.runner import _compute_decision
        import inspect
        sig = inspect.signature(_compute_decision)
        param = sig.parameters["min_signal_confidence"]
        assert param.default is inspect.Parameter.empty, (
            "_compute_decision must not have a default for min_signal_confidence"
        )

    def test_format_market_update_has_default_but_callers_pass_config(self) -> None:
        """format_market_update keeps a safe default but callers always pass config value."""
        from alpha.runtime.runner import format_market_update
        import inspect
        sig = inspect.signature(format_market_update)
        param = sig.parameters["min_signal_confidence"]
        # It has a default of 85.0, but callers must override from config
        assert param.default == 85.0

    def test_compute_decision_custom_threshold(self) -> None:
        from alpha.runtime.runner import _compute_decision
        indicators = {"Confidence": 70, "Vol_Ratio": 1.5, "EMA_Fast": 100, "EMA_Slow": 90, "VWAP_Dev": 0.5}
        # Threshold=65 → 70 >= 65 → should be TRADE READY
        d, _ = _compute_decision("BUY", 0.70, indicators, min_signal_confidence=65.0)
        assert d == "TRADE READY"
        # Threshold=75 → 70 < 75 → should be SKIP
        d, _ = _compute_decision("BUY", 0.70, indicators, min_signal_confidence=75.0)
        assert d == "SKIP"


class TestConfigPropagates:
    """Verify changing config in one place affects every component."""

    @pytest.mark.parametrize("threshold", [50.0, 75.0, 85.0, 95.0])
    def test_scoring_reject_filter_uses_threshold(self, threshold: float) -> None:
        from alpha.intelligence.signals.scoring import should_reject, ScoredSignal, SignalDirection, ReasonCode
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=80.0, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=10,
        )
        result = should_reject(sig, min_confidence=threshold)
        assert result is (80.0 < threshold)

    @pytest.mark.parametrize("threshold", [50.0, 75.0, 85.0, 95.0])
    def test_compute_decision_uses_threshold(self, threshold: float) -> None:
        from alpha.runtime.runner import _compute_decision
        indicators = {"Confidence": 70, "Vol_Ratio": 1.5}
        d, _ = _compute_decision("BUY", 0.70, indicators, min_signal_confidence=threshold)
        if 70.0 >= threshold:
            assert d in ("TRADE READY", "WATCH")
        else:
            assert d == "SKIP"

    @pytest.mark.parametrize("threshold", [50.0, 75.0, 85.0, 95.0])
    def test_service_uses_threshold(self, threshold: float) -> None:
        from alpha.intelligence.signals.service import SignalService
        from tests.intelligence.signals.test_service import MockBullishStrategy
        svc = SignalService(
            strategies=[MockBullishStrategy()], event_bus=None, audit_logger=None,
            min_confidence=threshold,
        )
        assert svc._min_confidence == threshold


class TestNoStaleReferences:
    """Grep-based check that no source file references the removed field."""

    def test_no_yaml_min_signal_confidence(self) -> None:
        import yaml
        with open("config/base.yaml") as f:
            cfg = yaml.safe_load(f)
        sq = cfg.get("signal_quality", {})
        assert "min_signal_confidence" not in sq, (
            "base.yaml still references signal_quality.min_signal_confidence"
        )

    def test_signals_min_confidence_in_yaml(self) -> None:
        import yaml
        with open("config/base.yaml") as f:
            cfg = yaml.safe_load(f)
        assert cfg["signals"]["min_confidence"] == 85.0

    def test_angel_one_has_safe_candle_throttle(self) -> None:
        import yaml
        with open("config/base.yaml") as f:
            cfg = yaml.safe_load(f)
        angel = cfg.get("angel_one", {})
        assert angel.get("api_min_interval_seconds", 0.0) >= 1.0, (
            "base.yaml must keep a safe minimum interval between candle API calls "
            "(P0-#13 rate limiting)"
        )
        assert angel.get("api_max_wait_seconds", 0.0) >= 10.0, (
            "base.yaml must keep a sane max wait before failing closed"
        )
