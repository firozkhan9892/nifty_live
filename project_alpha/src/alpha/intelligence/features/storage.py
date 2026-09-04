"""Feature storage and export.

Supports CSV export (always available) and Parquet export (if pyarrow or
fastparquet is installed).  Exports include schema metadata for auditability.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

from alpha.intelligence.features.exceptions import FeatureValidationError
from alpha.intelligence.features.models import FeatureSet


class FeatureStorage:
    """Export FeatureSet objects to CSV or Parquet files.

    Usage::

        storage = FeatureStorage()
        storage.to_csv(feature_set, "features/nifty_features.csv")
        storage.to_parquet(feature_set, "features/nifty_features.parquet")
    """

    def to_csv(
        self,
        feature_set: FeatureSet,
        path: str | Path,
        include_metadata: bool = True,
    ) -> Path:
        """Export a FeatureSet to a CSV file.

        Format:
            - timestamp column first
            - one feature column per feature name
            - optional schema comment lines at the top
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        all_names = feature_set.feature_names
        fieldnames = ["timestamp"] + all_names

        with open(path, "w", newline="") as f:
            if include_metadata:
                f.write(f"# instrument: {feature_set.instrument}\n")
                f.write(f"# timeframe: {feature_set.timeframe}\n")
                f.write(f"# n_vectors: {len(feature_set)}\n")
                f.write(f"# n_features: {len(all_names)}\n")

            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for vector in feature_set:
                row: dict[str, Any] = {"timestamp": vector.timestamp.isoformat()}
                for name in all_names:
                    row[name] = vector.get(name)
                writer.writerow(row)

        return path

    def to_parquet(
        self,
        feature_set: FeatureSet,
        path: str | Path,
    ) -> Path:
        """Export a FeatureSet to Parquet.

        Falls back to CSV if parquet dependencies are not installed.
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        try:
            import pandas as pd  # noqa: F401
            df = feature_set.to_dataframe()
            if df.empty:
                raise FeatureValidationError("Cannot export empty FeatureSet to Parquet")
            df.to_parquet(path, index=True)
            return path
        except ImportError:
            csv_path = path.with_suffix(".csv")
            return self.to_csv(feature_set, csv_path)

    def to_buffer(
        self,
        feature_set: FeatureSet,
        format: str = "csv",
    ) -> io.StringIO:
        """Export a FeatureSet to an in-memory buffer (useful for testing)."""
        buf = io.StringIO()
        all_names = feature_set.feature_names
        fieldnames = ["timestamp"] + all_names
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        for vector in feature_set:
            row: dict[str, Any] = {"timestamp": vector.timestamp.isoformat()}
            for name in all_names:
                row[name] = vector.get(name)
            writer.writerow(row)
        buf.seek(0)
        return buf

    def export_metadata(
        self,
        metadata: Any,
        path: str | Path,
    ) -> Path:
        """Export feature metadata as JSON."""
        import json
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        if hasattr(metadata, "model_dump"):
            data = metadata.model_dump()
        elif hasattr(metadata, "dict"):
            data = metadata.dict()
        else:
            data = dict(metadata)

        data["_generated_at"] = data.get("generated_at", "")
        if hasattr(data.get("generated_at"), "isoformat"):
            data["_generated_at"] = data["generated_at"].isoformat()

        with open(path, "w") as f:
            json.dump(data, f, indent=2, default=str)

        return path
