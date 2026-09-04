"""Tests for feature domain models: FeatureValue, FeatureVector, FeatureSet, FeatureSchema, FeatureMetadata."""

import datetime

import numpy as np
import pytest

from alpha.intelligence.features.models import (
    FeatureGroup,
    FeatureMetadata,
    FeatureSchema,
    FeatureSet,
    FeatureValue,
    FeatureVector,
)

T1 = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc)
T2 = datetime.datetime(2024, 1, 2, 9, 15, tzinfo=datetime.timezone.utc)
T3 = datetime.datetime(2024, 1, 3, 9, 15, tzinfo=datetime.timezone.utc)


# ---------------------------------------------------------------------------
# FeatureValue
# ---------------------------------------------------------------------------


class TestFeatureValue:
    def test_basic(self):
        fv = FeatureValue(name="rsi_14", value=45.5, timestamp=T1)
        assert fv.name == "rsi_14"
        assert fv.value == 45.5
        assert fv.is_valid

    def test_nan_value(self):
        fv = FeatureValue(name="rsi_14", value=float("nan"), timestamp=T1)
        assert not fv.is_valid

    def test_inf_value(self):
        fv = FeatureValue(name="inf_feature", value=float("inf"), timestamp=T1)
        assert not fv.is_valid

    def test_coerces_numpy_float(self):
        fv = FeatureValue(name="test", value=np.float64(42.0), timestamp=T1)
        assert fv.value == 42.0
        assert isinstance(fv.value, float)

    def test_coerces_numpy_int(self):
        fv = FeatureValue(name="test", value=np.int32(7), timestamp=T1)
        assert fv.value == 7.0


# ---------------------------------------------------------------------------
# FeatureVector
# ---------------------------------------------------------------------------


class TestFeatureVector:
    def test_empty(self):
        fv = FeatureVector(timestamp=T1)
        assert len(fv) == 0
        assert fv.names == []

    def test_add_feature(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="rsi", value=50.0, timestamp=T1))
        assert "rsi" in fv
        assert fv.get("rsi") == 50.0

    def test_get_default(self):
        fv = FeatureVector(timestamp=T1)
        assert np.isnan(fv.get("missing"))

    def test_get_custom_default(self):
        fv = FeatureVector(timestamp=T1)
        assert fv.get("missing", -1.0) == -1.0

    def test_getitem(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="x", value=10.0, timestamp=T1))
        assert fv["x"] == 10.0

    def test_contains(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="x", value=1.0, timestamp=T1))
        assert "x" in fv
        assert "y" not in fv

    def test_to_array(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="a", value=1.0, timestamp=T1))
        fv.add(FeatureValue(name="b", value=2.0, timestamp=T1))
        arr = fv.to_array(["a", "b"])
        np.testing.assert_array_equal(arr, [1.0, 2.0])

    def test_to_array_subset(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="a", value=1.0, timestamp=T1))
        fv.add(FeatureValue(name="b", value=2.0, timestamp=T1))
        arr = fv.to_array(["b"])
        np.testing.assert_array_equal(arr, [2.0])

    def test_to_dict(self):
        fv = FeatureVector(timestamp=T1)
        fv.add(FeatureValue(name="x", value=3.0, timestamp=T1))
        assert fv.to_dict() == {"x": 3.0}

    def test_len(self):
        fv = FeatureVector(timestamp=T1)
        assert len(fv) == 0
        fv.add(FeatureValue(name="x", value=1.0, timestamp=T1))
        assert len(fv) == 1


# ---------------------------------------------------------------------------
# FeatureSet
# ---------------------------------------------------------------------------


class TestFeatureSet:
    def test_empty(self):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        assert len(fs) == 0
        assert fs.feature_names == []

    def test_add_vector(self):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        v1 = FeatureVector(timestamp=T1)
        v1.add(FeatureValue(name="rsi", value=50.0, timestamp=T1))
        fs.add_vector(v1)
        assert len(fs) == 1
        assert fs[0]["rsi"] == 50.0

    def test_rejects_unsorted(self):
        with pytest.raises(Exception):
            FeatureSet(
                instrument="NIFTY",
                timeframe="1d",
                vectors=[
                    FeatureVector(timestamp=T2),
                    FeatureVector(timestamp=T1),
                ],
            )

    def test_prevents_out_of_order_add(self):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        fs.add_vector(FeatureVector(timestamp=T1))
        with pytest.raises(Exception):
            fs.add_vector(FeatureVector(timestamp=T2.replace(year=2023)))

    def test_iteration(self):
        fs = FeatureSet(
            instrument="NIFTY",
            timeframe="1d",
            vectors=[FeatureVector(timestamp=T1), FeatureVector(timestamp=T2)],
        )
        timestamps = [v.timestamp for v in fs]
        assert timestamps == [T1, T2]

    def test_feature_names(self):
        v1 = FeatureVector(timestamp=T1)
        v1.add(FeatureValue(name="a", value=1.0, timestamp=T1))
        v2 = FeatureVector(timestamp=T2)
        v2.add(FeatureValue(name="a", value=2.0, timestamp=T2))
        v2.add(FeatureValue(name="b", value=3.0, timestamp=T2))
        fs = FeatureSet(instrument="NIFTY", timeframe="1d", vectors=[v1, v2])
        assert fs.feature_names == ["a", "b"]

    def test_start_end_time(self):
        fs = FeatureSet(
            instrument="NIFTY",
            timeframe="1d",
            vectors=[FeatureVector(timestamp=T1), FeatureVector(timestamp=T2)],
        )
        assert fs.start_time == T1
        assert fs.end_time == T2

    def test_empty_start_end(self):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        assert fs.start_time is None
        assert fs.end_time is None

    def test_to_dataframe(self):
        v1 = FeatureVector(timestamp=T1)
        v1.add(FeatureValue(name="x", value=10.0, timestamp=T1))
        fs = FeatureSet(instrument="NIFTY", timeframe="1d", vectors=[v1])
        df = fs.to_dataframe()
        assert "x" in df.columns
        assert df.iloc[0]["x"] == 10.0


# ---------------------------------------------------------------------------
# FeatureSchema
# ---------------------------------------------------------------------------


class TestFeatureSchema:
    def test_basic(self):
        s = FeatureSchema(
            name="rsi_14",
            group=FeatureGroup.TECHNICAL,
            description="RSI 14",
            min_value=0.0,
            max_value=100.0,
            unit="index",
            requires_lookback=16,
        )
        assert s.name == "rsi_14"
        assert s.group == FeatureGroup.TECHNICAL

    def test_default_group(self):
        s = FeatureSchema(name="custom")
        assert s.group == FeatureGroup.CUSTOM


# ---------------------------------------------------------------------------
# FeatureMetadata
# ---------------------------------------------------------------------------


class TestFeatureMetadata:
    def test_basic(self):
        meta = FeatureMetadata(instrument="NIFTY", timeframe="1d", n_vectors=10, n_features=5)
        assert meta.instrument == "NIFTY"
        assert meta.n_vectors == 10
        assert meta.n_features == 5
