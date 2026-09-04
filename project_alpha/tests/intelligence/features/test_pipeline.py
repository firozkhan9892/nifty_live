"""Tests for FeaturePipeline orchestrator."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.calculators.price_features import (
    CandleBodyFeature,
    LogReturnFeature,
    PercentReturnFeature,
)
from alpha.intelligence.features.exceptions import (
    DataLeakageError,
    FeatureValidationError,
    InsufficientFeatureDataError,
)
from alpha.intelligence.features.pipeline import FeaturePipeline
from alpha.intelligence.market_data.models import Candle, TimeFrame


def _mc(o, h, l, c, v=1000, i=0):
    ts = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=i)
    return Candle(
        instrument="NIFTY", interval=TimeFrame.D1,
        open=float(o), high=float(h), low=float(l), close=float(c),
        volume=int(v), timestamp=ts,
    )


def _candles(n=30):
    return [_mc(100, 101, 99, 100 + p, i=k) for k, p in enumerate(range(n))]


class TestFeaturePipelineInit:
    def test_empty_calculators_raises(self):
        with pytest.raises(FeatureValidationError, match="calculator"):
            FeaturePipeline(calculators=[])

    def test_single_calculator(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        assert len(p.calculators) == 1

    def test_max_lookback(self):
        p = FeaturePipeline(calculators=[
            CandleBodyFeature(),
            LogReturnFeature(period=5),
        ])
        assert p.max_lookback() == 6


class TestFeaturePipelineRun:
    def test_basic_run(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        c = _candles(10)
        fs = p.run(c, instrument="NIFTY")
        assert fs.instrument == "NIFTY"
        assert len(fs) == 10
        assert "candle_body_frac" in fs.feature_names

    def test_returns_one_vector_per_candle(self):
        p = FeaturePipeline(calculators=[LogReturnFeature(period=1)])
        c = _candles(5)
        fs = p.run(c)
        assert len(fs) == 5

    def test_merges_multiple_calculators(self):
        p = FeaturePipeline(calculators=[
            CandleBodyFeature(),
            LogReturnFeature(period=1),
        ])
        c = _candles(10)
        fs = p.run(c)
        names = fs.feature_names
        assert "candle_body_frac" in names
        assert "log_return_1" in names

    def test_empty_candles_raises(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        with pytest.raises(FeatureValidationError, match="Empty"):
            p.run([])

    def test_unsorted_candles_raises(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        c = [
            _mc(100, 101, 99, 100, i=1),
            _mc(100, 101, 99, 100, i=0),
        ]
        with pytest.raises(FeatureValidationError, match="Unsorted"):
            p.run(c)

    def test_insufficient_data_raises(self):
        p = FeaturePipeline(calculators=[LogReturnFeature(period=20)])
        c = _candles(5)
        with pytest.raises(InsufficientFeatureDataError, match="Need at least"):
            p.run(c)


class TestFeaturePipelineValidation:
    def test_validate_no_leakage(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        c = _candles(10)
        fs = p.run(c)
        p.validate_no_leakage(c, fs)

    def test_validate_no_leakage_mismatch_raises(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        c = _candles(10)
        fs = p.run(c)
        fs2 = (_ for _ in range(5))
        with pytest.raises(DataLeakageError):
            from alpha.intelligence.features.models import FeatureSet
            bad_fs = FeatureSet(instrument="NIFTY", timeframe="1d", vectors=fs.vectors[:5])
            p.validate_no_leakage(c, bad_fs)

    def test_validate_deterministic(self):
        p = FeaturePipeline(calculators=[
            CandleBodyFeature(),
            LogReturnFeature(period=1),
            PercentReturnFeature(period=1),
        ])
        c = _candles(20)
        fs1, fs2 = p.validate_deterministic(c, instrument="NIFTY")
        assert len(fs1) == len(fs2)
        for v1, v2 in zip(fs1, fs2):
            for name in v1.features:
                val1 = v1.features[name]
                val2 = v2.features[name]
                if np.isnan(val1) and np.isnan(val2):
                    continue
                assert val1 == val2


class TestFeaturePipelineMetadata:
    def test_build_metadata(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        c = _candles(10)
        fs = p.run(c, instrument="NIFTY")
        meta = p.build_metadata(fs)
        assert meta.instrument == "NIFTY"
        assert meta.n_vectors == 10
        assert meta.n_features == 2
        assert len(meta.feature_schemas) == 2

    def test_schemas(self):
        p = FeaturePipeline(calculators=[
            CandleBodyFeature(),
            LogReturnFeature(period=1),
        ])
        schemas = p.schemas()
        names = [s.name for s in schemas]
        assert "candle_body_frac" in names
        assert "log_return_1" in names
        assert len(schemas) == 3  # candle_body_frac, candle_is_bullish, log_return_1


class TestFeaturePipelineHigherTimeframe:
    def test_align_ht(self):
        p = FeaturePipeline(calculators=[CandleBodyFeature()])
        base = _candles(10)
        ht_candles = [
            _mc(100, 105, 95, 102, i=0),
            _mc(102, 108, 98, 105, i=2),
            _mc(105, 110, 100, 108, i=5),
        ]
        aligned = p._align_higher_timeframe(base, ht_candles)
        assert len(aligned) == len(base)
        assert aligned[0] is not None
        assert aligned[3] is None
        assert aligned[5] is not None


class TestBuildDefaultPipeline:
    def test_build_default(self):
        from alpha.intelligence.features.pipeline import build_default_pipeline
        pipeline, empty_fs = build_default_pipeline(instrument="NIFTY", timeframe=TimeFrame.D1)
        assert len(pipeline.calculators) >= 15
        assert empty_fs.instrument == "NIFTY"
        assert empty_fs.timeframe == "1d"
        assert len(empty_fs) == 0

    @staticmethod
    def _all_feature_names(pipeline):
        names: set[str] = set()
        for calc in pipeline.calculators:
            names.update(calc.feature_names)
        return names

    def test_d1_excludes_opening_range(self):
        from alpha.intelligence.features.pipeline import build_default_pipeline
        pipeline, _ = build_default_pipeline(instrument="NIFTY", timeframe=TimeFrame.D1)
        names = self._all_feature_names(pipeline)
        assert "opening_range_high" not in names
        assert "breakout_above_or" not in names
        assert "sr_band_width_50" in names
        assert "sr_support_dist_50" in names
        assert "sr_resistance_dist_50" in names

    def test_intraday_includes_opening_range(self):
        from alpha.intelligence.features.pipeline import build_default_pipeline
        pipeline, _ = build_default_pipeline(instrument="NIFTY", timeframe=TimeFrame.M5)
        names = self._all_feature_names(pipeline)
        assert "opening_range_high" in names
        assert "breakout_above_or" in names
        assert "sr_band_width_50" in names
