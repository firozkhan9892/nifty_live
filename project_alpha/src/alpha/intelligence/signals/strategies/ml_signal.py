"""ML-driven signal strategy.

Uses a trained model from the ML registry to generate trading signals
from live candle data. Feature engineering mirrors the training flow
(``build_default_pipeline``) so the feature names match the persisted
model exactly (the ML pipeline rejects feature mismatches).

Classification label mapping (see :mod:`alpha.ml.labels`):
    0 = DOWN  -> BEARISH signal
    1 = FLAT  -> no signal (``None``)
    2 = UP    -> BULLISH signal

The signal confidence is derived from the model's own probability when
available, then re-scored against market context by the confidence
engine exactly like every rule-based strategy.
"""

from __future__ import annotations

import math

from alpha.infrastructure.logging.app_logger import get_logger
from alpha.intelligence.features.models import FeatureSet, FeatureVector
from alpha.intelligence.features.pipeline import FeaturePipeline
from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
)
from alpha.ml.exceptions import MLError
from alpha.ml.pipeline import MLPipeline
from alpha.ml.registry import ModelRegistry

logger = get_logger(__name__)

_DOWN, _FLAT, _UP = 0.0, 1.0, 2.0


class MLSignalStrategy(SignalStrategy):
    """Generate trading signals from a trained ML model.

    Configurable parameters (passed via ``params`` dict):
        model_id: str             — Model ID returned by ``alpha ml train``.
        confidence_threshold: float — Minimum raw model confidence to emit a signal.
        max_candles: int          — Maximum candles fed to the feature pipeline.
    """

    def __init__(
        self,
        model_id: str,
        pipeline: MLPipeline | None = None,
        feature_pipeline: FeaturePipeline | None = None,
        confidence_threshold: float = 60.0,
        max_candles: int = 200,
        registry_path: str = "models/",
    ) -> None:
        if not model_id:
            raise ValueError("model_id is required for MLSignalStrategy")
        self._model_id = model_id
        self._pipeline = pipeline or MLPipeline(registry=ModelRegistry(registry_path))
        self._feature_pipeline = feature_pipeline
        self._confidence_threshold = confidence_threshold
        self._max_candles = max_candles
        self._model_feature_names: list[str] | None = None
        self._meta = StrategyMeta(
            strategy_id=f"ml_{model_id[:8]}",
            name="ML Model Signal",
            description=f"Signals from trained ML model {model_id}",
            required_lookback=55,
        )

    @property
    def meta(self) -> StrategyMeta:
        return self._meta

    async def generate_signal(
        self,
        candles: list[Candle],
        run_id: str = "",
        request_id: str = "",
    ) -> ScoredSignal | None:
        """Generate a signal from the ML model's latest prediction.

        Returns ``None`` (no signal) when there is insufficient data,
        the model predicts FLAT, the model is not confident enough, or
        inference fails — so the live runtime never crashes on ML errors.
        """
        if len(candles) < self.meta.required_lookback:
            return None

        try:
            feature_set = self._compute_features(candles)
            result = self._pipeline.predict(self._model_id, feature_set)
        except MLError as e:
            logger.warning(
                "ML signal inference skipped",
                model_id=self._model_id,
                error=str(e),
                run_id=run_id,
            )
            return None
        except Exception as e:
            logger.warning(
                "ML signal inference failed",
                model_id=self._model_id,
                error=str(e),
                run_id=run_id,
            )
            return None

        if not result.predictions:
            return None

        prediction = float(result.predictions[-1])
        probability = None
        if (
            result.probabilities
            and len(result.probabilities) == len(result.predictions)
        ):
            probability = float(result.probabilities[-1])

        if _FLAT - 0.5 < prediction < _FLAT + 0.5:
            return None

        if prediction >= _FLAT + 0.5:
            direction = SignalDirection.BULLISH
            reason_code = ReasonCode.ML_BULLISH
            reason = f"ML model {self._model_id} predicts UP"
        else:
            direction = SignalDirection.BEARISH
            reason_code = ReasonCode.ML_BEARISH
            reason = f"ML model {self._model_id} predicts DOWN"

        confidence = self._prediction_confidence(prediction, probability)
        if confidence < self._confidence_threshold:
            logger.info(
                "ML signal rejected (low confidence)",
                model_id=self._model_id,
                prediction=prediction,
                confidence=confidence,
                threshold=self._confidence_threshold,
                run_id=run_id,
            )
            return None

        instrument = candles[-1].instrument
        price = float(candles[-1].close)
        return score_signal(
            strategy_id=self.meta.strategy_id,
            instrument=instrument,
            direction=direction,
            raw_confidence=confidence,
            reason_code=reason_code,
            reason=reason,
            quantity=1,
            metadata={
                "current_price": price,
                "model_id": self._model_id,
                "model_prediction": prediction,
                "model_probability": probability,
                "model_confidence": confidence,
            },
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _compute_features(self, candles: list[Candle]) -> FeatureSet:
        """Compute the training-time feature set over the latest candles.

        The computed set is filtered down to the model's expected feature
        columns: training drops all-NaN columns (e.g. support/resistance
        features that need more history than was available), so inference
        must present exactly the same columns the model was trained on.
        """
        if self._feature_pipeline is None:
            from alpha.intelligence.features.pipeline import build_default_pipeline

            self._feature_pipeline, _ = build_default_pipeline()
        window = candles[-self._max_candles :]
        feature_set = self._feature_pipeline.run(
            window,
            instrument=candles[-1].instrument,
        )
        return self._filter_to_model_features(feature_set)

    def _filter_to_model_features(self, feature_set: FeatureSet) -> FeatureSet:
        """Restrict a feature set to the columns the model was trained on.

        Training drops all-NaN columns and any rows still missing values
        (the dataset builder drops incomplete samples), so inference must
        mirror that: keep only the model's expected columns and drop rows
        that contain NaN. The last surviving row is the most recent
        complete feature vector.
        """
        expected = self._model_feature_names
        if expected is None:
            expected = self._resolve_model_feature_names()
            self._model_feature_names = expected
        if not expected:
            return feature_set
        vectors = [
            FeatureVector(
                timestamp=v.timestamp,
                features={name: v.features.get(name, float("nan")) for name in expected},
            )
            for v in feature_set.vectors
            if all(math.isfinite(v.features.get(name, float("nan"))) for name in expected)
        ]
        return FeatureSet(
            instrument=feature_set.instrument,
            timeframe=feature_set.timeframe,
            vectors=vectors,
        )

    def _resolve_model_feature_names(self) -> list[str]:
        """Load the feature columns the model expects from the registry."""
        try:
            registry = self._pipeline.registry
            metadata = registry.load_metadata(self._model_id)
        except Exception:
            return []
        return metadata.feature_names or []

    @staticmethod
    def _prediction_confidence(prediction: float, probability: float | None) -> float:
        """Confidence from the model's vote and (when available) probability.

        ``probability`` is the probability the model assigns to FLAT
        (the positive class of the persisted pipeline). A low FLAT
        probability strengthens the directional vote; without any
        probability we fall back to a neutral 65.
        """
        if probability is None:
            return 65.0
        strength = max(0.0, min(1.0, 1.0 - probability))
        return round(50.0 + strength * 45.0, 1)
