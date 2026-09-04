"""Model evaluation metrics.

Provides classification metrics, regression metrics, and trading-relevant metrics.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt

from alpha.ml.exceptions import ModelEvaluationError

FloatArray = npt.NDArray[np.float64]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_same_length(y_true: FloatArray, y_pred: FloatArray) -> None:
    if len(y_true) != len(y_pred):
        raise ModelEvaluationError(
            f"y_true ({len(y_true)}) and y_pred ({len(y_pred)}) must have same length"
        )
    if len(y_true) == 0:
        raise ModelEvaluationError("Empty prediction arrays")


def _safe_div(a: float, b: float) -> float:
    return float(a / b) if b != 0 else 0.0


# ---------------------------------------------------------------------------
# Classification metrics
# ---------------------------------------------------------------------------


def classification_metrics(
    y_true: FloatArray,
    y_pred: FloatArray,
    positive_class: float = 2.0,
) -> dict[str, float]:
    """Compute standard classification metrics.

    Supports binary metrics for UP (positive_class) vs rest.
    """
    _require_same_length(y_true, y_pred)

    # Filter out NaN
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    yt = y_true[mask]
    yp = y_pred[mask]

    if len(yt) == 0:
        raise ModelEvaluationError("No valid predictions after NaN removal")

    n = len(yt)

    # Accuracy
    accuracy = float(np.mean(yt == yp))

    # Confusion matrix components
    tp = float(np.sum((yt == positive_class) & (yp == positive_class)))
    fp = float(np.sum((yt != positive_class) & (yp == positive_class)))
    fn = float(np.sum((yt == positive_class) & (yp != positive_class)))

    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)

    return {
        "accuracy": round(accuracy, 6),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "n_samples": int(n),
        "n_true_positives": int(tp),
        "n_false_positives": int(fp),
        "n_false_negatives": int(fn),
    }


def confusion_matrix(
    y_true: FloatArray,
    y_pred: FloatArray,
    labels: list[float] | None = None,
) -> dict[str, Any]:
    """Compute confusion matrix counts.

    Returns dict with 'matrix' (list of lists), 'labels', and 'n'.
    """
    _require_same_length(y_true, y_pred)
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    yt = y_true[mask]
    yp = y_pred[mask]

    if labels is None:
        labels = sorted(set(np.concatenate([yt, yp])))
    label_to_idx = {lbl: i for i, lbl in enumerate(labels)}
    n_labels = len(labels)
    mat = np.zeros((n_labels, n_labels), dtype=int)
    for t, p in zip(yt, yp):
        if t in label_to_idx and p in label_to_idx:
            mat[label_to_idx[t], label_to_idx[p]] += 1

    return {
        "matrix": mat.tolist(),
        "labels": [float(l) for l in labels],
        "n": int(len(yt)),
    }


# ---------------------------------------------------------------------------
# Regression metrics
# ---------------------------------------------------------------------------


def regression_metrics(y_true: FloatArray, y_pred: FloatArray) -> dict[str, float]:
    """Compute standard regression metrics."""
    _require_same_length(y_true, y_pred)
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    yt = y_true[mask]
    yp = y_pred[mask]

    if len(yt) == 0:
        raise ModelEvaluationError("No valid predictions after NaN removal")

    errors = yt - yp
    mae = float(np.mean(np.abs(errors)))
    rmse = float(np.sqrt(np.mean(errors ** 2)))

    return {
        "mae": round(mae, 6),
        "rmse": round(rmse, 6),
        "n_samples": int(len(yt)),
    }


# ---------------------------------------------------------------------------
# Trading-relevant metrics
# ---------------------------------------------------------------------------


def directional_accuracy(y_true: FloatArray, y_pred: FloatArray) -> float:
    """Fraction of predictions where sign matches actual sign."""
    _require_same_length(y_true, y_pred)
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    yt = y_true[mask]
    yp = y_pred[mask]

    if len(yt) == 0:
        return 0.0
    same_direction = np.sign(yt) == np.sign(yp)
    return float(np.mean(same_direction))


def trading_metrics(
    y_true: FloatArray,
    y_pred: FloatArray,
    positive_class: float = 2.0,
) -> dict[str, float]:
    """Compute trading-relevant metrics.

    Returns:
        hit_rate: fraction UP predictions that actually go UP
        long_signal_pct: fraction of predictions that are UP (long)
        short_signal_pct: fraction of predictions that are DOWN (short)
        flat_signal_pct: fraction of predictions that are FLAT
        avg_predicted_return: mean of predicted value (regression)
        avg_actual_return: mean of actual return
    """
    _require_same_length(y_true, y_pred)
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    yt = y_true[mask]
    yp = y_pred[mask]

    if len(yt) == 0:
        return {}

    n = float(len(yt))
    n_long = float(np.sum(yp == positive_class))
    n_short = float(np.sum(yp == 0.0))
    n_flat = float(np.sum(yp == 1.0))

    hit = float(np.sum((yp == positive_class) & (yt == positive_class)))
    hit_rate = _safe_div(hit, n_long) if n_long > 0 else 0.0

    return {
        "hit_rate": round(hit_rate, 6),
        "long_signal_pct": round(n_long / n * 100, 2),
        "short_signal_pct": round(n_short / n * 100, 2),
        "flat_signal_pct": round(n_flat / n * 100, 2),
        "avg_predicted_return": round(float(np.mean(yp)), 6),
        "avg_actual_return": round(float(np.mean(yt)), 6),
        "n_predictions": int(n),
    }


# ---------------------------------------------------------------------------
# Combined evaluation
# ---------------------------------------------------------------------------


def evaluate(
    y_true: FloatArray,
    y_pred: FloatArray,
    task: str = "classification",
) -> dict[str, float]:
    """Run all applicable metrics for the given task.

    Args:
        y_true: Ground truth labels.
        y_pred: Predicted labels.
        task: 'classification' or 'regression'.

    Returns:
        Dict of metric name → value.
    """
    if task == "classification":
        result = classification_metrics(y_true, y_pred)
        result["directional_accuracy"] = round(directional_accuracy(y_true, y_pred), 6)
        result.update(trading_metrics(y_true, y_pred))
        return result
    elif task == "regression":
        result = regression_metrics(y_true, y_pred)
        result["directional_accuracy"] = round(directional_accuracy(y_true, y_pred), 6)
        result.update(trading_metrics(y_true, y_pred))
        return result
    else:
        raise ModelEvaluationError(f"Unknown task: {task}")
