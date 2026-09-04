"""Model registry — save/load metadata, metrics, versioning.

No binary model persistence is required. The registry saves:
    - metadata JSON (model config, training params, feature names)
    - metrics JSON (train & test metrics)
    - versioned subdirectories per model
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from alpha.ml.exceptions import MLError
from alpha.ml.models import ModelMetadata, TrainingResult


class ModelRegistry:
    """Saves and loads model metadata and metrics.

    Directory structure::

        models/
            {model_id}/
                metadata.json
                metrics.json
    """

    def __init__(self, base_path: str = "models/") -> None:
        self._base_path = Path(base_path)
        self._base_path.mkdir(parents=True, exist_ok=True)

    def save_metadata(self, metadata: ModelMetadata) -> Path:
        """Save model metadata as JSON."""
        model_dir = self._model_dir(metadata.model_id)
        model_dir.mkdir(parents=True, exist_ok=True)

        path = model_dir / "metadata.json"
        data = self._serialize(metadata)
        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)
        return path

    def save_metrics(self, model_id: str, metrics: dict[str, Any]) -> Path:
        """Save training/test metrics as JSON."""
        model_dir = self._model_dir(model_id)
        model_dir.mkdir(parents=True, exist_ok=True)

        path = model_dir / "metrics.json"
        with open(path, "w") as f:
            json.dump(metrics, f, indent=2, default=str)
        return path

    def load_metadata(self, model_id: str) -> ModelMetadata:
        """Load model metadata from JSON."""
        path = self._model_dir(model_id) / "metadata.json"
        if not path.exists():
            raise MLError(f"Metadata not found for model {model_id}")
        with open(path) as f:
            data = json.load(f)
        return ModelMetadata(**data)

    def load_metrics(self, model_id: str) -> dict[str, Any]:
        """Load training/test metrics from JSON."""
        path = self._model_dir(model_id) / "metrics.json"
        if not path.exists():
            raise MLError(f"Metrics not found for model {model_id}")
        with open(path) as f:
            return json.load(f)  # type: ignore[no-any-return]

    def save_training_result(self, result: TrainingResult) -> dict[str, Path]:
        """Save full training result (metadata + metrics) and return paths."""
        paths = {}
        if result.metadata:
            paths["metadata"] = self.save_metadata(result.metadata)
        if result.train_metrics or result.test_metrics:
            metrics = {
                "train": result.train_metrics,
                "test": result.test_metrics,
                "n_train": result.n_train,
                "n_test": result.n_test,
                "model_type": result.model_type,
                "success": result.success,
            }
            paths["metrics"] = self.save_metrics(result.model_id, metrics)
        return paths

    def model_exists(self, model_id: str) -> bool:
        """Check if a model directory exists."""
        return self._model_dir(model_id).exists()

    def list_models(self) -> list[str]:
        """List all model IDs in the registry."""
        if not self._base_path.exists():
            return []
        return [d.name for d in self._base_path.iterdir() if d.is_dir()]

    def model_dir(self, model_id: str) -> Path:
        """Return the directory path for a given model ID."""
        return self._base_path / model_id

    def _model_dir(self, model_id: str) -> Path:
        return self._base_path / model_id

    @staticmethod
    def _serialize(obj: Any) -> dict[str, Any]:
        if hasattr(obj, "model_dump"):
            return obj.model_dump()  # type: ignore[no-any-return]
        if hasattr(obj, "dict"):
            return obj.dict()  # type: ignore[no-any-return]
        return dict(obj)
