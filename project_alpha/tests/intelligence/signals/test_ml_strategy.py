"""Tests for the ML-driven signal strategy.

Unit tests inject a fake predictor and a fake feature pipeline so the
strategy logic is fully deterministic. One integration test exercises
the real path: feature pipeline -> sklearn model -> prediction.
"""

from __future__ import annotations

import datetime

import pytest

from alpha.intelligence.features.models import FeatureSet
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
)
from alpha.intelligence.signals.strategies.ml_signal import MLSignalStrategy
from alpha.ml.exceptions import ModelPredictionError
from alpha.ml.models import PredictionResult


def _candles(n: int = 60) -> list[Candle]:
    base = datetime.datetime(2026, 8, 1, 5, 0, tzinfo=datetime.timezone.utc)
    return [
        Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=100.0 + i * 0.1,
            high=101.0 + i * 0.1,
            low=99.0 + i * 0.1,
            close=100.0 + i * 0.1,
            volume=100000,
            timestamp=base + datetime.timedelta(days=i),
            is_complete=True,
        )
        for i in range(n)
    ]


def _volatile_candles(n: int = 90) -> list[Candle]:
    """Candles with a sine-wave close so labels span DOWN/FLAT/UP."""
    import math

    base = datetime.datetime(2026, 8, 1, 5, 0, tzinfo=datetime.timezone.utc)
    candles = []
    for i in range(n):
        close = 100.0 + 12.0 * math.sin(i / 4.0)
        candles.append(
            Candle(
                instrument="NIFTY",
                interval=TimeFrame.D1,
                open=close - 0.5,
                high=close + 2.0,
                low=close - 2.0,
                close=close,
                volume=100000,
                timestamp=base + datetime.timedelta(days=i),
                is_complete=True,
            )
        )
    return candles


class _FakePredictor:
    """Duck-typed MLPipeline with a canned PredictionResult."""

    def __init__(
        self, result: PredictionResult | None = None, exc: Exception | None = None
    ) -> None:
        self._result = result
        self._exc = exc
        self.calls: list[str] = []

    def predict(self, model_id: str, feature_set: FeatureSet) -> PredictionResult:
        self.calls.append(model_id)
        if self._exc is not None:
            raise self._exc
        return self._result


class _FakeFeaturePipeline:
    """Duck-typed FeaturePipeline returning an empty FeatureSet."""

    def __init__(self) -> None:
        self.called = 0

    def run(self, candles: list[Candle], instrument: str = "") -> FeatureSet:
        self.called += 1
        return FeatureSet(instrument=instrument, timeframe="1d", vectors=[])


def _result(predictions: list[float], probabilities: list[float] | None = None) -> PredictionResult:
    return PredictionResult(
        model_id="abc12345",
        timestamps=[datetime.datetime(2026, 8, 1, tzinfo=datetime.timezone.utc)] * len(predictions),
        predictions=predictions,
        probabilities=probabilities,
    )


class TestMLSignalStrategyConstruction:
    def test_requires_model_id(self) -> None:
        with pytest.raises(ValueError, match="model_id"):
            MLSignalStrategy(model_id="")

    def test_strategy_id_derived_from_model(self) -> None:
        strategy = MLSignalStrategy(model_id="abc12345")
        assert strategy.meta.strategy_id == "ml_abc12345"

    def test_required_lookback(self) -> None:
        strategy = MLSignalStrategy(model_id="abc12345")
        assert strategy.meta.required_lookback == 55


class TestMLSignalStrategyLogic:
    async def test_insufficient_data_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles(n=5))
        assert result is None

    async def test_flat_prediction_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([1.0], [0.9])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert result is None

    async def test_mid_band_prediction_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([0.75], [0.5])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert result is None

    async def test_up_prediction_emits_bullish_signal(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([2.0], [0.3])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert isinstance(result, ScoredSignal)
        assert result.direction == SignalDirection.BULLISH
        assert result.reason_code == ReasonCode.ML_BULLISH
        assert result.strategy_id == "ml_abc12345"
        assert result.instrument == "NIFTY"
        assert result.quantity == 1
        assert result.confidence == pytest.approx(81.5)
        assert result.metadata["model_id"] == "abc12345"
        assert result.metadata["model_prediction"] == 2.0
        assert result.metadata["current_price"] == pytest.approx(105.9)

    async def test_down_prediction_emits_bearish_signal(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([0.0], [0.2])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert isinstance(result, ScoredSignal)
        assert result.direction == SignalDirection.BEARISH
        assert result.reason_code == ReasonCode.ML_BEARISH

    async def test_low_confidence_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([2.0], [0.95])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert result is None

    async def test_confidence_threshold_zero_allows_weak_signal(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([2.0], [0.99])),
            feature_pipeline=_FakeFeaturePipeline(),
            confidence_threshold=0.0,
        )
        result = await strategy.generate_signal(_candles())
        assert isinstance(result, ScoredSignal)

    async def test_no_probability_falls_back_to_neutral_confidence(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(result=_result([2.0])),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert isinstance(result, ScoredSignal)
        assert result.confidence == 65.0

    async def test_missing_model_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(exc=ModelPredictionError("No pipeline found")),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert result is None

    async def test_unexpected_error_returns_none(self) -> None:
        strategy = MLSignalStrategy(
            model_id="abc12345",
            pipeline=_FakePredictor(exc=RuntimeError("boom")),
            feature_pipeline=_FakeFeaturePipeline(),
        )
        result = await strategy.generate_signal(_candles())
        assert result is None


class TestMLSignalStrategyIntegration:
    async def test_trained_model_produces_signal(self, tmp_path) -> None:
        from alpha.intelligence.features.calculators.indicator_features import RsiFeature
        from alpha.intelligence.features.calculators.price_features import (
            CandleRangeFeature,
            PercentReturnFeature,
        )
        from alpha.intelligence.features.pipeline import FeaturePipeline
        from alpha.ml.models import (
            DatasetConfig,
            LabelConfig,
            MLConfig,
            SplitMethod,
            TrainTestSplitConfig,
        )
        from alpha.ml.pipeline import MLPipeline
        from alpha.ml.registry import ModelRegistry

        def build_features() -> FeaturePipeline:
            return FeaturePipeline(
                calculators=[
                    PercentReturnFeature(period=1),
                    CandleRangeFeature(),
                    RsiFeature(period=14),
                ],
                base_timeframe=TimeFrame.D1,
            )

        registry = ModelRegistry(str(tmp_path / "models"))
        feature_pipeline = build_features()
        candles = _volatile_candles()
        feature_set = feature_pipeline.run(candles, instrument="NIFTY")
        close_prices = [c.close for c in candles]

        config = MLConfig(
            enabled=True,
            model_type="sklearn",
            labels=LabelConfig(horizon=1),
            split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=0.7),
            dataset=DatasetConfig(min_samples=1),
        )
        pipe = MLPipeline(config=config, registry=registry)
        result = pipe.run(feature_set, close_prices, instrument="NIFTY", timeframe="1d")
        assert result.success, result.error_message
        assert (registry.model_dir(result.model_id) / "pipeline.joblib").exists()

        strategy = MLSignalStrategy(
            model_id=result.model_id,
            pipeline=pipe,
            feature_pipeline=build_features(),
        )
        signal = await strategy.generate_signal(candles)
        assert signal is None or (
            isinstance(signal, ScoredSignal)
            and signal.direction in (SignalDirection.BULLISH, SignalDirection.BEARISH)
            and signal.strategy_id.startswith("ml_")
        )
