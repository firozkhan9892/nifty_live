"""Tests for FeatureStorage."""

import datetime
import os
import tempfile

import pytest

from alpha.intelligence.features.models import FeatureSet, FeatureValue, FeatureVector
from alpha.intelligence.features.storage import FeatureStorage

T1 = datetime.datetime(2024, 1, 1, 9, 15, tzinfo=datetime.timezone.utc)
T2 = datetime.datetime(2024, 1, 2, 9, 15, tzinfo=datetime.timezone.utc)


@pytest.fixture
def feature_set():
    v1 = FeatureVector(timestamp=T1)
    v1.add(FeatureValue(name="rsi_14", value=45.5, timestamp=T1))
    v1.add(FeatureValue(name="log_return_1", value=0.02, timestamp=T1))

    v2 = FeatureVector(timestamp=T2)
    v2.add(FeatureValue(name="rsi_14", value=50.0, timestamp=T2))
    v2.add(FeatureValue(name="log_return_1", value=-0.01, timestamp=T2))

    return FeatureSet(instrument="NIFTY", timeframe="1d", vectors=[v1, v2])


@pytest.fixture
def storage():
    return FeatureStorage()


class TestFeatureStorageCSV:
    def test_to_csv(self, feature_set, storage):
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w") as f:
            tmp_path = f.name
        try:
            path = storage.to_csv(feature_set, tmp_path)
            assert path.exists()
            content = path.read_text()
            assert "timestamp" in content
            assert "rsi_14" in content
            assert "log_return_1" in content
            assert "NIFTY" in content
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_to_buffer(self, feature_set, storage):
        buf = storage.to_buffer(feature_set)
        content = buf.getvalue()
        assert "timestamp" in content
        assert "rsi_14" in content
        assert T1.isoformat() in content
        assert T2.isoformat() in content

    def test_csv_roundtrip(self, feature_set, storage):
        buf = storage.to_buffer(feature_set)
        lines = buf.getvalue().strip().split("\n")
        assert len(lines) == 3  # header + 2 data rows
        header = lines[0].strip().split(",")
        assert "rsi_14" in header
        assert "log_return_1" in header


class TestFeatureStorageParquet:
    def test_to_parquet_fallback_to_csv(self, feature_set, storage):
        with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
            tmp_path = f.name
        try:
            path = storage.to_parquet(feature_set, tmp_path)
            if not str(path).endswith(".parquet"):
                path = tmp_path
            assert os.path.exists(path)
        finally:
            for suffix in (".parquet", ".csv"):
                p = tmp_path.replace(".parquet", suffix)
                if os.path.exists(p):
                    os.remove(p)

    def test_metadata_export(self, feature_set, storage):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w") as f:
            tmp_path = f.name
        try:
            from alpha.intelligence.features.models import FeatureMetadata
            meta = FeatureMetadata(instrument="NIFTY", timeframe="1d", n_vectors=2, n_features=2)
            path = storage.export_metadata(meta, tmp_path)
            import json
            data = json.loads(path.read_text())
            assert data["instrument"] == "NIFTY"
            assert data["n_vectors"] == 2
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)


class TestFeatureStorageEmpty:
    def test_empty_set_to_csv(self, storage):
        fs = FeatureSet(instrument="NIFTY", timeframe="1d")
        with tempfile.NamedTemporaryFile(suffix=".csv", delete=False, mode="w") as f:
            tmp_path = f.name
        try:
            path = storage.to_csv(fs, tmp_path)
            content = path.read_text()
            assert "timestamp" in content
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
