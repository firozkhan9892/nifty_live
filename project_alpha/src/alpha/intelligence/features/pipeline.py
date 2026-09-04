"""FeaturePipeline — orchestrates multiple calculators over candle data.

Accepts a list of FeatureCalculator instances and runs them over
a candle series, merging the results into a single FeatureSet.

Handles:
    - Multi-timeframe alignment (higher timeframe features aligned to base)
    - Data leakage validation (no future candles used)
    - Insufficient data gracefully (vectors padded with NaN)
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.features.calculators.base import FeatureCalculator
from alpha.intelligence.features.exceptions import (
    DataLeakageError,
    FeatureCalculationError,
    FeatureValidationError,
    InsufficientFeatureDataError,
)
from alpha.intelligence.features.models import (
    FeatureMetadata,
    FeatureSchema,
    FeatureSet,
    FeatureVector,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame


_INTRADAY_TIMEFRAMES = {
    TimeFrame.M1,
    TimeFrame.M5,
    TimeFrame.M15,
    TimeFrame.M30,
    TimeFrame.H1,
    TimeFrame.H2,
}


class FeaturePipeline:
    """Orchestrates multiple FeatureCalculators over a candle series.

    Usage::

        pipeline = FeaturePipeline(calculators=[...], base_timeframe=TimeFrame.D1)
        feature_set = pipeline.run(candles, instrument="NIFTY")
        pipeline.validate_no_leakage(candles, feature_set)
    """

    def __init__(
        self,
        calculators: list[FeatureCalculator],
        base_timeframe: TimeFrame = TimeFrame.D1,
    ) -> None:
        if not calculators:
            raise FeatureValidationError("At least one calculator is required")
        self._calculators = calculators
        self._base_timeframe = base_timeframe

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(
        self,
        candles: list[Candle],
        instrument: str = "",
        run_id: str = "",
    ) -> FeatureSet:
        self._validate_candles(candles)
        self._check_sufficient_data(candles)

        # Run each calculator
        all_vectors: list[list[FeatureVector]] = []
        for calc in self._calculators:
            try:
                vectors = calc.calculate(candles)
            except Exception as e:
                raise FeatureCalculationError(
                    f"Calculator {type(calc).__name__} failed: {e}"
                ) from e
            if len(vectors) != len(candles):
                raise FeatureCalculationError(
                    f"{type(calc).__name__} returned {len(vectors)} vectors "
                    f"for {len(candles)} candles"
                )
            all_vectors.append(vectors)

        # Merge vectors by index
        merged: list[FeatureVector] = []
        n = len(candles)
        for i in range(n):
            merged_vec = FeatureVector(timestamp=candles[i].timestamp)
            for calc_vectors in all_vectors:
                for name, val in calc_vectors[i].features.items():
                    merged_vec.features[name] = val
            merged.append(merged_vec)

        return FeatureSet(
            instrument=instrument,
            timeframe=self._base_timeframe.value,
            vectors=merged,
        )

    @property
    def calculators(self) -> list[FeatureCalculator]:
        return list(self._calculators)

    def schemas(self) -> list[FeatureSchema]:
        result: list[FeatureSchema] = []
        seen: set[str] = set()
        for calc in self._calculators:
            for schema in calc.schemas:
                if schema.name not in seen:
                    seen.add(schema.name)
                    result.append(schema)
        return result

    def build_metadata(self, feature_set: FeatureSet) -> FeatureMetadata:
        return FeatureMetadata(
            instrument=feature_set.instrument,
            timeframe=feature_set.timeframe,
            feature_schemas=self.schemas(),
            n_vectors=len(feature_set),
            n_features=len(feature_set.feature_names),
            data_start=feature_set.start_time,
            data_end=feature_set.end_time,
        )

    def max_lookback(self) -> int:
        """Return the maximum lookback across all calculators."""
        return max(c.required_lookback for c in self._calculators) if self._calculators else 1

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate_no_leakage(self, candles: list[Candle], feature_set: FeatureSet) -> None:
        """Ensure every feature vector timestamp matches its candle timestamp."""
        if len(candles) != len(feature_set):
            raise DataLeakageError(
                f"Candle count ({len(candles)}) != feature vector count ({len(feature_set)})"
            )
        for i, (candle, vector) in enumerate(zip(candles, feature_set)):
            if candle.timestamp != vector.timestamp:
                raise DataLeakageError(
                    f"Index {i}: candle timestamp {candle.timestamp} != "
                    f"vector timestamp {vector.timestamp}"
                )

    def validate_deterministic(
        self, candles: list[Candle], instrument: str = ""
    ) -> tuple[FeatureSet, FeatureSet]:
        """Run the pipeline twice and verify outputs are identical."""
        fs1 = self.run(candles, instrument=instrument)
        fs2 = self.run(candles, instrument=instrument)
        for i, (v1, v2) in enumerate(zip(fs1, fs2)):
            for name in set(list(v1.features.keys()) + list(v2.features.keys())):
                val1 = v1.features.get(name, float("nan"))
                val2 = v2.features.get(name, float("nan"))
                if np.isnan(val1) and np.isnan(val2):
                    continue
                if val1 != val2:
                    raise FeatureValidationError(
                        f"Non-deterministic output at index {i}, feature '{name}': "
                        f"{val1} != {val2}"
                    )
        return fs1, fs2

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_candles(candles: list[Candle]) -> None:
        if not candles:
            raise FeatureValidationError("Empty candle list")
        for i in range(1, len(candles)):
            if candles[i].timestamp < candles[i - 1].timestamp:
                raise FeatureValidationError(
                    f"Unsorted candles at index {i}: {candles[i].timestamp} "
                    f"before {candles[i - 1].timestamp}"
                )

    def _check_sufficient_data(self, candles: list[Candle]) -> None:
        needed = self.max_lookback()
        if len(candles) < needed:
            raise InsufficientFeatureDataError(
                f"Need at least {needed} candles for feature computation, "
                f"got {len(candles)}"
            )

    def _align_higher_timeframe(
        self,
        base_candles: list[Candle],
        ht_candles: list[Candle],
    ) -> list[Candle | None]:
        """Align higher-timeframe candles to base candle timestamps.
        Returns one HT candle per base candle (None if no alignment).
        No future data is used: HT candle must be complete before or at
        the base timestamp.
        """
        aligned: list[Candle | None] = []
        ht_idx = 0
        for base_c in base_candles:
            best: Candle | None = None
            while ht_idx < len(ht_candles) and ht_candles[ht_idx].timestamp <= base_c.timestamp:
                best = ht_candles[ht_idx]
                ht_idx += 1
            aligned.append(best)
        return aligned


def build_default_pipeline(
    instrument: str = "",
    timeframe: TimeFrame = TimeFrame.D1,
    run_id: str = "",
) -> tuple[FeaturePipeline, FeatureSet]:
    """Convenience: build a pipeline with sensible defaults and run it.

    Returns (pipeline, empty_feature_set).  Caller must provide candles.
    """
    from alpha.intelligence.features.calculators.indicator_features import (
        AtrNormalizedFeature,
        EmaDistanceFeature,
        RollingVolatilityFeature,
        RsiFeature,
        VolumeRatioFeature,
        VwapDistanceFeature,
    )
    from alpha.intelligence.features.calculators.market_structure_features import (
        BreakoutDistanceFeature,
        HigherHighLowerLowFeature,
        OpeningRangeBreakoutFeature,
        PreviousDayHighLowFeature,
        SupportResistanceDistanceFeature,
        TrendStrengthFeature,
    )
    from alpha.intelligence.features.calculators.price_features import (
        CandleBodyFeature,
        CandleRangeFeature,
        GapFeature,
        LogReturnFeature,
        PercentReturnFeature,
        RollingReturnFeature,
    )
    from alpha.intelligence.features.news_sentiment import NewsSentimentFeature

    calculators: list[FeatureCalculator] = [
        # News sentiment
        NewsSentimentFeature(max_age_hours=48),
        # Price / return
        LogReturnFeature(period=1),
        LogReturnFeature(period=5),
        LogReturnFeature(period=20),
        PercentReturnFeature(period=1),
        RollingReturnFeature(window=5),
        CandleBodyFeature(),
        CandleRangeFeature(),
        GapFeature(),
        # Indicators
        RsiFeature(period=14),
        EmaDistanceFeature(period=20),
        VwapDistanceFeature(period=20),
        AtrNormalizedFeature(period=14),
        VolumeRatioFeature(period=20),
        RollingVolatilityFeature(window=20),
        # Market structure
        HigherHighLowerLowFeature(lookback=5),
        TrendStrengthFeature(period=14),
        BreakoutDistanceFeature(lookback=20),
        *(
            [OpeningRangeBreakoutFeature()]
            if timeframe in _INTRADAY_TIMEFRAMES
            else []
        ),
        PreviousDayHighLowFeature(),
        SupportResistanceDistanceFeature(lookback=50),
    ]

    pipeline = FeaturePipeline(calculators=calculators, base_timeframe=timeframe)
    return pipeline, FeatureSet(instrument=instrument, timeframe=timeframe.value)
