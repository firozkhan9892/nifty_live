"""Time-series train/test split utilities.

All splits are chronological — no random shuffling.
Supports: simple chronological, walk-forward, expanding window, rolling window.
"""

from __future__ import annotations

import datetime

from alpha.ml.exceptions import TrainTestSplitError
from alpha.ml.models import DatasetSplit, SplitMethod, TrainTestSplitConfig


def _validate_timestamps(timestamps: list[datetime.datetime]) -> None:
    if not timestamps:
        raise TrainTestSplitError("Empty timestamp list")
    for i in range(1, len(timestamps)):
        if timestamps[i] < timestamps[i - 1]:
            raise TrainTestSplitError(
                f"Unsorted timestamps at index {i}: {timestamps[i]} < {timestamps[i - 1]}"
            )


def chronological_split(
    timestamps: list[datetime.datetime],
    train_pct: float = 0.7,
) -> DatasetSplit:
    """Simple chronological train/test split."""
    _validate_timestamps(timestamps)
    n = len(timestamps)
    split_idx = max(1, int(n * train_pct))
    if split_idx >= n:
        raise TrainTestSplitError(
            f"train_pct={train_pct} results in split_idx={split_idx} >= n={n}"
        )
    return DatasetSplit(
        fold_index=0,
        train_indices=list(range(0, split_idx)),
        test_indices=list(range(split_idx, n)),
        train_start=timestamps[0],
        train_end=timestamps[split_idx - 1],
        test_start=timestamps[split_idx],
        test_end=timestamps[-1],
    )


def _validate_split_params(n: int, config: TrainTestSplitConfig) -> None:
    if n < 2:
        raise TrainTestSplitError(f"Need at least 2 samples, got {n}")
    if config.n_splits < 2:
        raise TrainTestSplitError(f"n_splits must be >= 2, got {config.n_splits}")


def walk_forward_splits(
    timestamps: list[datetime.datetime],
    config: TrainTestSplitConfig | None = None,
) -> list[DatasetSplit]:
    """Generate walk-forward train/test splits.

    Each fold: train on fixed-size window, test on next window.
    Train window slides forward by step_size.
    """
    if config is None:
        config = TrainTestSplitConfig(method=SplitMethod.WALK_FORWARD)

    _validate_timestamps(timestamps)
    n = len(timestamps)

    window = config.window_size if config.window_size > 0 else max(10, n // 3)
    step = config.step_size if config.step_size > 0 else window // 2

    if window >= n:
        raise TrainTestSplitError(f"Window size {window} >= total samples {n}")

    splits: list[DatasetSplit] = []
    fold = 0
    start = 0
    while start + window < n:
        train_end = start + window
        test_end = min(train_end + step, n)

        splits.append(DatasetSplit(
            fold_index=fold,
            train_indices=list(range(start, train_end)),
            test_indices=list(range(train_end, test_end)),
            train_start=timestamps[start],
            train_end=timestamps[train_end - 1],
            test_start=timestamps[train_end],
            test_end=timestamps[test_end - 1],
        ))
        start += step
        fold += 1

    if not splits:
        raise TrainTestSplitError("No splits generated — check window_size and step_size")
    return splits


def expanding_window_splits(
    timestamps: list[datetime.datetime],
    config: TrainTestSplitConfig | None = None,
) -> list[DatasetSplit]:
    """Generate expanding window splits.

    Each fold: train grows, test is fixed-size window after train.
    """
    if config is None:
        config = TrainTestSplitConfig(method=SplitMethod.EXPANDING_WINDOW)

    _validate_timestamps(timestamps)
    n = len(timestamps)
    _validate_split_params(n, config)

    initial_train = max(1, n // (config.n_splits + 1))
    test_window = max(1, (n - initial_train) // config.n_splits)

    splits: list[DatasetSplit] = []
    for fold in range(config.n_splits):
        train_end = initial_train + fold * test_window
        test_end = min(train_end + test_window, n)
        if train_end >= n:
            break
        if test_end - train_end == 0:
            break
        splits.append(DatasetSplit(
            fold_index=fold,
            train_indices=list(range(0, train_end)),
            test_indices=list(range(train_end, test_end)),
            train_start=timestamps[0],
            train_end=timestamps[train_end - 1],
            test_start=timestamps[train_end],
            test_end=timestamps[test_end - 1],
        ))

    if len(splits) < 1:
        raise TrainTestSplitError("No expanding window splits generated — reduce n_splits or increase data")
    return splits


def rolling_window_splits(
    timestamps: list[datetime.datetime],
    config: TrainTestSplitConfig | None = None,
) -> list[DatasetSplit]:
    """Generate rolling window splits.

    Each fold: fixed-size train window, fixed-size test window.
    Both slide forward together.
    """
    if config is None:
        config = TrainTestSplitConfig(method=SplitMethod.ROLLING_WINDOW)

    _validate_timestamps(timestamps)
    n = len(timestamps)

    window = config.window_size if config.window_size > 0 else max(10, n // 3)
    step = config.step_size if config.step_size > 0 else max(1, window // 4)

    if window >= n:
        raise TrainTestSplitError(f"Window size {window} >= total samples {n}")

    splits: list[DatasetSplit] = []
    fold = 0
    start = 0
    while start + window < n:
        train_end = start + window
        test_window = min(step, n - train_end)
        test_end = train_end + test_window
        if test_end - train_end == 0:
            break
        splits.append(DatasetSplit(
            fold_index=fold,
            train_indices=list(range(start, train_end)),
            test_indices=list(range(train_end, test_end)),
            train_start=timestamps[start],
            train_end=timestamps[train_end - 1],
            test_start=timestamps[train_end],
            test_end=timestamps[test_end - 1],
        ))
        start += step
        fold += 1

    if not splits:
        raise TrainTestSplitError("No rolling window splits generated")
    return splits


def create_splits(
    timestamps: list[datetime.datetime],
    config: TrainTestSplitConfig,
) -> list[DatasetSplit]:
    """Dispatch to the appropriate split method based on config."""
    if config.method == SplitMethod.CHRONOLOGICAL:
        split = chronological_split(timestamps, config.train_pct)
        return [split]
    elif config.method == SplitMethod.WALK_FORWARD:
        return walk_forward_splits(timestamps, config)
    elif config.method == SplitMethod.EXPANDING_WINDOW:
        return expanding_window_splits(timestamps, config)
    elif config.method == SplitMethod.ROLLING_WINDOW:
        return rolling_window_splits(timestamps, config)
    else:
        raise TrainTestSplitError(f"Unknown split method: {config.method}")
