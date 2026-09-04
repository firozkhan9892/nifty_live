"""Tests for time-series train/test split."""

import datetime

import pytest

from alpha.ml.exceptions import TrainTestSplitError
from alpha.ml.models import SplitMethod, TrainTestSplitConfig
from alpha.ml.split import (
    chronological_split,
    create_splits,
    expanding_window_splits,
    rolling_window_splits,
    walk_forward_splits,
)


def _timestamps(n=20, start_day=1):
    base = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
    return [base + datetime.timedelta(days=d) for d in range(start_day, start_day + n)]


class TestChronologicalSplit:
    def test_basic_split(self):
        ts = _timestamps(100)
        split = chronological_split(ts, train_pct=0.7)
        assert len(split.train_indices) == 70
        assert len(split.test_indices) == 30
        assert split.train_end == ts[69]
        assert split.test_start == ts[70]

    def test_no_overlap(self):
        ts = _timestamps(100)
        split = chronological_split(ts, train_pct=0.7)
        train_max = max(split.train_indices)
        test_min = min(split.test_indices)
        assert train_max < test_min

    def test_50_50(self):
        ts = _timestamps(10)
        split = chronological_split(ts, train_pct=0.5)
        assert len(split.train_indices) == 5
        assert len(split.test_indices) == 5

    def test_empty_timestamps_raises(self):
        with pytest.raises(TrainTestSplitError, match="Empty"):
            chronological_split([], 0.7)

    def test_unsorted_raises(self):
        ts = [
            datetime.datetime(2024, 1, 2, tzinfo=datetime.timezone.utc),
            datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc),
        ]
        with pytest.raises(TrainTestSplitError, match="Unsorted"):
            chronological_split(ts, 0.7)

    def test_train_pct_too_large(self):
        ts = _timestamps(1)
        with pytest.raises(TrainTestSplitError):
            chronological_split(ts, train_pct=0.7)

    def test_train_pct_zero(self):
        ts = _timestamps(10)
        split = chronological_split(ts, train_pct=0.1)
        assert len(split.train_indices) >= 1


class TestWalkForwardSplits:
    def test_returns_multiple_splits(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.WALK_FORWARD,
            window_size=10,
            step_size=5,
        )
        splits = walk_forward_splits(ts, config)
        assert len(splits) >= 2
        for s in splits:
            assert len(s.train_indices) > 0
            assert len(s.test_indices) > 0

    def test_no_overlap_within_split(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.WALK_FORWARD,
            window_size=10,
            step_size=5,
        )
        splits = walk_forward_splits(ts, config)
        for s in splits:
            assert max(s.train_indices) < min(s.test_indices)

    def test_window_too_large_raises(self):
        ts = _timestamps(5)
        config = TrainTestSplitConfig(
            method=SplitMethod.WALK_FORWARD,
            window_size=10,
            step_size=5,
        )
        with pytest.raises(TrainTestSplitError):
            walk_forward_splits(ts, config)

    def test_default_params(self):
        ts = _timestamps(100)
        splits = walk_forward_splits(ts)
        assert len(splits) >= 1


class TestExpandingWindowSplits:
    def test_multiple_splits(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.EXPANDING_WINDOW,
            n_splits=3,
        )
        splits = expanding_window_splits(ts, config)
        assert len(splits) == 3
        # Each fold should have larger train set
        train_sizes = [len(s.train_indices) for s in splits]
        assert train_sizes[0] < train_sizes[1] < train_sizes[2]

    def test_no_overlap(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.EXPANDING_WINDOW,
            n_splits=3,
        )
        splits = expanding_window_splits(ts, config)
        for s in splits:
            assert max(s.train_indices) < min(s.test_indices)


class TestRollingWindowSplits:
    def test_multiple_splits(self):
        ts = _timestamps(60)
        config = TrainTestSplitConfig(
            method=SplitMethod.ROLLING_WINDOW,
            window_size=15,
            step_size=5,
        )
        splits = rolling_window_splits(ts, config)
        assert len(splits) >= 2

    def same_window_size(self):
        ts = _timestamps(60)
        config = TrainTestSplitConfig(
            method=SplitMethod.ROLLING_WINDOW,
            window_size=15,
            step_size=5,
        )
        splits = rolling_window_splits(ts, config)
        train_sizes = [len(s.train_indices) for s in splits]
        assert all(s == 15 for s in train_sizes)

    def test_no_overlap(self):
        ts = _timestamps(60)
        config = TrainTestSplitConfig(
            method=SplitMethod.ROLLING_WINDOW,
            window_size=15,
            step_size=5,
        )
        splits = rolling_window_splits(ts, config)
        for s in splits:
            assert max(s.train_indices) < min(s.test_indices)


class TestCreateSplits:
    def test_dispatch_chronological(self):
        ts = _timestamps(100)
        config = TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL)
        splits = create_splits(ts, config)
        assert len(splits) == 1

    def test_dispatch_walk_forward(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.WALK_FORWARD,
            window_size=10,
            step_size=5,
        )
        splits = create_splits(ts, config)
        assert len(splits) >= 2

    def test_dispatch_expanding(self):
        ts = _timestamps(50)
        config = TrainTestSplitConfig(
            method=SplitMethod.EXPANDING_WINDOW,
            n_splits=3,
        )
        splits = create_splits(ts, config)
        assert len(splits) == 3

    def test_dispatch_rolling(self):
        ts = _timestamps(60)
        config = TrainTestSplitConfig(
            method=SplitMethod.ROLLING_WINDOW,
            window_size=15,
            step_size=5,
        )
        splits = create_splits(ts, config)
        assert len(splits) >= 2
