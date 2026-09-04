"""ML domain models: configs, metadata, results.

All models use Pydantic v2 for validation and serialization.
"""

from __future__ import annotations

import datetime
from enum import Enum

from pydantic import BaseModel, Field

from alpha.common.utils import generate_uuid, utc_now

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class LabelType(str, Enum):
    CLASSIFICATION = "classification"
    REGRESSION = "regression"


class LabelDirection(str, Enum):
    UP = "UP"
    DOWN = "DOWN"
    FLAT = "FLAT"


class SplitMethod(str, Enum):
    CHRONOLOGICAL = "chronological"
    WALK_FORWARD = "walk_forward"
    EXPANDING_WINDOW = "expanding_window"
    ROLLING_WINDOW = "rolling_window"


# ---------------------------------------------------------------------------
# Config models
# ---------------------------------------------------------------------------


class LabelConfig(BaseModel):
    """Configuration for label generation."""

    horizon: int = Field(default=1, ge=1, le=1000, description="Number of periods forward for label")
    flat_threshold_pct: float = Field(default=0.5, ge=0.0, le=10.0, description="% threshold for FLAT classification")
    label_type: LabelType = Field(default=LabelType.CLASSIFICATION, description="Type of label to generate")


class DatasetConfig(BaseModel):
    """Configuration for dataset construction."""

    min_samples: int = Field(default=50, ge=1, le=1_000_000, description="Minimum samples required")
    drop_na_features: bool = Field(default=True, description="Drop rows with NaN features")
    drop_na_labels: bool = Field(default=True, description="Drop rows with NaN labels")
    validation_split_pct: float = Field(default=0.0, ge=0.0, lt=1.0, description="Holdout validation fraction")
    feature_columns: list[str] | None = Field(default=None, description="Subset of features (None = all)")


class TrainTestSplitConfig(BaseModel):
    """Configuration for chronological train/test splitting."""

    method: SplitMethod = Field(default=SplitMethod.CHRONOLOGICAL, description="Split method")
    train_pct: float = Field(default=0.7, ge=0.1, le=0.95, description="Fraction of data for training")
    n_splits: int = Field(default=5, ge=2, le=100, description="Number of folds for walk-forward/rolling")
    window_size: int = Field(default=0, ge=0, description="Window size for rolling (0 = auto)")
    step_size: int = Field(default=0, ge=0, description="Step size for walk-forward (0 = auto)")


class MLConfig(BaseModel):
    """Top-level ML configuration."""

    enabled: bool = Field(default=False, description="Globally enable ML components")
    dataset: DatasetConfig = Field(default_factory=DatasetConfig)
    labels: LabelConfig = Field(default_factory=LabelConfig)
    split: TrainTestSplitConfig = Field(default_factory=TrainTestSplitConfig)
    model_type: str = Field(default="majority_class", description="Default model type")
    registry_path: str = Field(default="models/", description="Path to model registry directory")


# ---------------------------------------------------------------------------
# Metadata and results
# ---------------------------------------------------------------------------


class ModelMetadata(BaseModel):
    """Metadata for a trained model."""

    model_id: str = Field(default_factory=generate_uuid, description="Unique model identifier")
    model_type: str = Field(..., description="Model class name (e.g. 'MajorityClassClassifier')")
    label_config: LabelConfig = Field(..., description="Label config used for training")
    dataset_config: DatasetConfig = Field(..., description="Dataset config used for training")
    split_config: TrainTestSplitConfig = Field(..., description="Split config used for training")
    n_train_samples: int = Field(default=0, ge=0, description="Number of training samples")
    n_test_samples: int = Field(default=0, ge=0, description="Number of test samples")
    n_features: int = Field(default=0, ge=0, description="Number of features used")
    feature_names: list[str] = Field(default_factory=list, description="Ordered feature names")
    instrument: str = Field(default="", description="Instrument trained on")
    timeframe: str = Field(default="", description="Timeframe of training data")
    training_date: str = Field(default_factory=lambda: utc_now().isoformat(), description="When training completed")
    framework_version: str = Field(default="alpha_ml_v1", description="Framework version identifier")


class TrainingResult(BaseModel):
    """Result of a model training run."""

    model_id: str = Field(default="", description="Model identifier")
    model_type: str = Field(default="", description="Model class name")
    success: bool = Field(default=False, description="Whether training succeeded")
    train_metrics: dict[str, float] = Field(default_factory=dict, description="Training metrics")
    test_metrics: dict[str, float] = Field(default_factory=dict, description="Test/validation metrics")
    n_train: int = Field(default=0, ge=0, description="Number of training samples")
    n_test: int = Field(default=0, ge=0, description="Number of test samples")
    label_distribution: dict[str, int] = Field(default_factory=dict, description="Label counts (classification)")
    error_message: str = Field(default="", description="Error message if training failed")
    metadata: ModelMetadata | None = Field(default=None, description="Full model metadata")
    elapsed_seconds: float = Field(default=0.0, ge=0.0, description="Training duration in seconds")


class PredictionResult(BaseModel):
    """Result of a model prediction."""

    model_id: str = Field(default="", description="Model identifier")
    timestamps: list[datetime.datetime] = Field(default_factory=list, description="Prediction timestamps")
    predictions: list[float] = Field(default_factory=list, description="Predicted values (class labels or regression)")
    probabilities: list[float] | None = Field(default=None, description="Prediction confidence (classification)")
    actuals: list[float] = Field(default_factory=list, description="Actual values for evaluation evaluation")


# ---------------------------------------------------------------------------
# SupervisedDataset
# ---------------------------------------------------------------------------


class SupervisedDataset(BaseModel):
    """A supervised learning dataset with aligned features and labels."""

    features: list[list[float]] = Field(default_factory=list, description="Feature matrix (n_samples x n_features)")
    labels: list[float] = Field(default_factory=list, description="Label vector (n_samples)")
    timestamps: list[datetime.datetime] = Field(default_factory=list, description="Sample timestamps")
    feature_names: list[str] = Field(default_factory=list, description="Feature column names")
    label_name: str = Field(default="", description="Label name")
    instrument: str = Field(default="", description="Instrument identifier")
    timeframe: str = Field(default="", description="Timeframe of the data")

    def __len__(self) -> int:
        return len(self.labels)

    @property
    def n_features(self) -> int:
        return len(self.feature_names)

    @property
    def is_classification(self) -> bool:
        return all(v in (0.0, 1.0, 2.0) for v in self.labels) if self.labels else False

    @property
    def class_distribution(self) -> dict[str, int]:
        from collections import Counter
        counts = Counter(self.labels)
        mapping = {0.0: "DOWN", 1.0: "FLAT", 2.0: "UP"}
        return {mapping.get(k, str(k)): int(v) for k, v in counts.items()}


class DatasetSplit(BaseModel):
    """One fold of a train/test split."""

    fold_index: int = Field(default=0, ge=0, description="Fold index")
    train_indices: list[int] = Field(default_factory=list, description="Training sample indices")
    test_indices: list[int] = Field(default_factory=list, description="Test sample indices")
    train_start: datetime.datetime | None = Field(default=None, description="Earliest training timestamp")
    train_end: datetime.datetime | None = Field(default=None, description="Latest training timestamp")
    test_start: datetime.datetime | None = Field(default=None, description="Earliest test timestamp")
    test_end: datetime.datetime | None = Field(default=None, description="Latest test timestamp")
