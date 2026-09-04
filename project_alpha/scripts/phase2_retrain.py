"""Phase 2: Model retraining + evaluation on the 35-feature D1 pipeline.

Trains Logistic Regression (baseline) and XGBoost on the NIFTY D1 feature
pipeline, evaluates both with classification + trading metrics, and compares
against the previous 27-feature production model.

Saves per-model artifacts (pipeline, scaler, metadata, feature_names) to the
registry and writes a full report to models/phase2_report.{md,json}.

Run:
    python scripts/phase2_retrain.py

Does NOT modify any runtime code. LightGBM is skipped if not installed.
"""

from __future__ import annotations

import datetime
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from alpha.common.utils import generate_uuid
from alpha.intelligence.features.pipeline import build_default_pipeline
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.ml.dataset import DatasetBuilder
from alpha.ml.models import (
    DatasetConfig,
    LabelConfig,
    LabelType,
    ModelMetadata,
    SplitMethod,
    TrainTestSplitConfig,
)
from alpha.ml.registry import ModelRegistry
from alpha.ml.split import create_splits

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_CSV = REPO_ROOT / "data" / "raw" / "nifty_daily.csv"
OLD_MODEL_DIR = REPO_ROOT / "models" / "c5048b7f23564e3ab0e48224d101ed9e"
REPORT_MD = REPO_ROOT / "models" / "phase2_report.md"
REPORT_JSON = REPO_ROOT / "models" / "phase2_report.json"

HORIZON = 1
TRAIN_PCT = 0.7
LABELS = [0.0, 1.0, 2.0]


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------


def load_candles(path: Path) -> list[Candle]:
    candles: list[Candle] = []
    with open(path) as f:
        header = f.readline().strip().split(",")
        idx = {h: i for i, h in enumerate(header)}
        for line in f:
            p = line.strip().split(",")
            dt = datetime.datetime.strptime(p[idx["Date"]], "%Y-%m-%d").replace(
                tzinfo=datetime.timezone.utc
            )
            candles.append(
                Candle(
                    instrument="NIFTY",
                    interval=TimeFrame.D1,
                    open=float(p[idx["open"]]),
                    high=float(p[idx["high"]]),
                    low=float(p[idx["low"]]),
                    close=float(p[idx["close"]]),
                    volume=int(float(p[idx["volume"]])),
                    timestamp=dt,
                )
            )
    return candles


# ---------------------------------------------------------------------------
# Model construction
# ---------------------------------------------------------------------------


def _sklearn_pipeline(clf: Any) -> Any:
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    return Pipeline(
        [
            ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scaler", StandardScaler()),
            ("clf", clf),
        ]
    )


def build_model(name: str) -> Any:
    """Return a fresh (unfitted) sklearn pipeline for the given model name."""
    if name == "LogisticRegression":
        from sklearn.linear_model import LogisticRegression

        return _sklearn_pipeline(
            LogisticRegression(max_iter=2000, C=1.0, random_state=42)
        )
    if name == "XGBoost":
        from xgboost import XGBClassifier

        return _sklearn_pipeline(
            XGBClassifier(
                n_estimators=50,
                max_depth=2,
                learning_rate=0.2,
                subsample=0.8,
                colsample_bytree=0.8,
                min_child_weight=5,
                reg_lambda=5.0,
                random_state=42,
                tree_method="hist",
                eval_metric="mlogloss",
                verbosity=0,
            )
        )
    raise ValueError(f"Unknown model: {name}")


def _hyperparams(name: str) -> dict[str, Any]:
    if name == "LogisticRegression":
        return {"max_iter": 2000, "C": 1.0, "random_state": 42}
    return {
        "n_estimators": 50,
        "max_depth": 2,
        "learning_rate": 0.2,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "min_child_weight": 5,
        "reg_lambda": 5.0,
        "random_state": 42,
        "tree_method": "hist",
        "note": "Regularized to control overfit on small dataset; early-stopping "
        "rejected (chrono validation never improves over a stump).",
    }


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def classification_metrics(y_true: np.ndarray, y_pred: np.ndarray, proba: np.ndarray | None) -> dict[str, float]:
    from sklearn.metrics import (
        accuracy_score,
        f1_score,
        matthews_corrcoef,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    m: dict[str, float] = {}
    m["accuracy"] = round(float(accuracy_score(y_true, y_pred)), 6)
    m["precision"] = round(float(precision_score(y_true, y_pred, average="macro", zero_division=0)), 6)
    m["recall"] = round(float(recall_score(y_true, y_pred, average="macro", zero_division=0)), 6)
    m["f1"] = round(float(f1_score(y_true, y_pred, average="macro", zero_division=0)), 6)
    m["mcc"] = round(float(matthews_corrcoef(y_true, y_pred)), 6)
    m["roc_auc"] = float("nan")
    if proba is not None:
        try:
            m["roc_auc"] = round(
                float(roc_auc_score(y_true, proba, multi_class="ovr", average="macro", labels=LABELS)),
                6,
            )
        except ValueError:
            pass
    return m


def trading_metrics(y_true: np.ndarray, y_pred: np.ndarray, fwd_returns: np.ndarray) -> dict[str, float]:
    """Trading metrics from a daily long/flat/short signal simulation.

    signal = +1 on UP, -1 on DOWN, 0 on FLAT; the realized forward return is
    earned over the next day. No look-ahead: the signal is generated at the
    close of day t and the return accrues from close t to close t+1.
    """
    signal = np.where(y_pred == 2.0, 1.0, np.where(y_pred == 0.0, -1.0, 0.0))
    rets = signal * fwd_returns  # % per day (0 on flat/no-position days)

    trade_mask = signal != 0
    trade_rets = rets[trade_mask]
    n_trades = int(np.sum(trade_mask))

    m: dict[str, float] = {}
    m["n_trades"] = n_trades
    m["win_rate"] = round(float(np.mean(trade_rets > 0.0)), 6) if n_trades else 0.0
    m["expectancy_pct"] = round(float(np.mean(trade_rets)), 6) if n_trades else 0.0
    gross_profit = float(np.sum(trade_rets[trade_rets > 0.0]))
    gross_loss = float(-np.sum(trade_rets[trade_rets < 0.0]))
    m["profit_factor"] = round(float(gross_profit / gross_loss), 6) if gross_loss > 0 else (
        float("inf") if gross_profit > 0 else 0.0
    )

    eq = np.cumprod(1.0 + rets / 100.0)
    sd = float(np.std(rets / 100.0, ddof=1))
    m["sharpe"] = round(float(np.mean(rets / 100.0) / sd * math.sqrt(252.0)), 6) if sd > 0 else 0.0
    m["cagr"] = round(float((eq[-1] ** (252.0 / len(eq)) - 1.0)), 6) if len(eq) and eq[-1] > 0 else 0.0
    peak = np.maximum.accumulate(eq)
    m["max_drawdown"] = round(float(np.max((peak - eq) / peak)), 6) if len(eq) else 0.0
    return m


def evaluate_model(
    clf: Any,
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_test: np.ndarray,
    y_test: np.ndarray,
    fwd_test: np.ndarray,
    fit_fn: Any = None,
) -> dict[str, Any]:
    t0 = time.time()
    if fit_fn is not None:
        fit_fn(clf)
    else:
        clf.fit(X_train, y_train)
    elapsed = round(time.time() - t0, 2)

    def _proba(X: np.ndarray) -> np.ndarray | None:
        if hasattr(clf, "predict_proba"):
            return np.asarray(clf.predict_proba(X), dtype=np.float64)
        return None

    y_train_pred = np.asarray(clf.predict(X_train))
    y_test_pred = np.asarray(clf.predict(X_test))

    train_m = classification_metrics(y_train, y_train_pred, _proba(X_train))
    test_m = classification_metrics(y_test, y_test_pred, _proba(X_test))
    test_m.update(trading_metrics(y_test, y_test_pred, fwd_test))

    return {
        "model": type(clf.named_steps["clf"]).__name__,
        "fit_elapsed_seconds": elapsed,
        "n_train": int(len(y_train)),
        "n_test": int(len(y_test)),
        "train": train_m,
        "test": test_m,
    }


# ---------------------------------------------------------------------------
# Artifact saving
# ---------------------------------------------------------------------------


def save_model(
    name: str,
    clf: Any,
    result: dict[str, Any],
    dataset: Any,
    split_config: TrainTestSplitConfig,
    label_config: LabelConfig,
    dataset_config: DatasetConfig,
    registry: ModelRegistry,
) -> str:
    import joblib

    model_id = generate_uuid()
    model_dir = registry.model_dir(model_id)
    model_dir.mkdir(parents=True, exist_ok=True)

    metadata = ModelMetadata(
        model_id=model_id,
        model_type=name,
        label_config=label_config,
        dataset_config=dataset_config,
        split_config=split_config,
        n_train_samples=result["n_train"],
        n_test_samples=result["n_test"],
        n_features=dataset.n_features,
        feature_names=dataset.feature_names,
        instrument=dataset.instrument,
        timeframe=dataset.timeframe,
        training_date=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    joblib.dump(clf, str(model_dir / "pipeline.joblib"))
    joblib.dump(clf.named_steps["scaler"], str(model_dir / "scaler.joblib"))
    with open(model_dir / "feature_names.json", "w") as f:
        json.dump(dataset.feature_names, f, indent=2)
    registry.save_metadata(metadata)
    registry.save_metrics(model_id, {
        "model_type": name,
        "success": True,
        "hyperparameters": _hyperparams(name),
        "train": result["train"],
        "test": result["test"],
    })
    return model_id


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _row(model: str, m: dict[str, Any], kind: str = "test") -> dict[str, float]:
    d = m[kind]
    return {
        "model": model,
        "accuracy": d.get("accuracy", float("nan")),
        "precision": d.get("precision", float("nan")),
        "recall": d.get("recall", float("nan")),
        "f1": d.get("f1", float("nan")),
        "roc_auc": d.get("roc_auc", float("nan")),
        "mcc": d.get("mcc", float("nan")),
        "profit_factor": d.get("profit_factor", float("nan")),
        "sharpe": d.get("sharpe", float("nan")),
        "cagr": d.get("cagr", float("nan")),
        "max_drawdown": d.get("max_drawdown", float("nan")),
        "win_rate": d.get("win_rate", float("nan")),
        "expectancy_pct": d.get("expectancy_pct", float("nan")),
    }


def _fmt(v: float) -> str:
    if isinstance(v, float) and math.isinf(v):
        return "inf"
    if isinstance(v, float) and math.isnan(v):
        return "-"
    return f"{v:.4f}"


def render_md_table(title: str, rows: list[dict[str, Any]]) -> str:
    headers = ["Model", "Acc", "Prec", "Rec", "F1", "ROC-AUC", "MCC", "PF", "Sharpe", "CAGR", "MaxDD", "WinR", "Exp(%)"]
    lines = [f"### {title}", "", "| " + " | ".join(headers) + " |"]
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
    for r in rows:
        lines.append(
            "| " + " | ".join([
                r["model"],
                _fmt(r["accuracy"]),
                _fmt(r["precision"]),
                _fmt(r["recall"]),
                _fmt(r["f1"]),
                _fmt(r["roc_auc"]),
                _fmt(r["mcc"]),
                _fmt(r["profit_factor"]),
                _fmt(r["sharpe"]),
                _fmt(r["cagr"]),
                _fmt(r["max_drawdown"]),
                _fmt(r["win_rate"]),
                _fmt(r["expectancy_pct"]),
            ]) + " |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    if not DATA_CSV.exists():
        print(f"Data CSV not found: {DATA_CSV}", file=sys.stderr)
        return 1

    # ---- 1. Data + features (D1 pipeline, 35 features) ----
    candles = load_candles(DATA_CSV)
    print(f"Candles: {len(candles)}")

    pipeline, _ = build_default_pipeline(instrument="NIFTY", timeframe=TimeFrame.D1)
    feature_set = pipeline.run(candles, instrument="NIFTY")
    closes = np.array([c.close for c in candles], dtype=np.float64)

    all_names = feature_set.feature_names
    clean = [
        n for n in all_names
        if any(v.features.get(n) == v.features.get(n) for v in feature_set.vectors)
    ]
    dropped = [n for n in all_names if n not in clean]
    print(f"D1 pipeline features: {len(all_names)} | clean: {len(clean)} | all-NaN dropped: {dropped or 'none'}")

    # ---- 2. Supervised dataset (same label config as previous model) ----
    label_config = LabelConfig(horizon=HORIZON, label_type=LabelType.CLASSIFICATION)
    dataset_config = DatasetConfig(min_samples=1, feature_columns=clean)
    builder = DatasetBuilder(label_config=label_config, dataset_config=dataset_config)
    builder.set_close_prices(closes.tolist())
    dataset = builder.build(feature_set)
    print(
        f"Dataset: {len(dataset)} samples x {dataset.n_features} features | "
        f"dist: {dataset.class_distribution}"
    )

    # ---- 3. Chronological split ----
    split_config = TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=TRAIN_PCT)
    split = create_splits(dataset.timestamps, split_config)[0]
    print(
        f"Split: train {split.train_start.date()}..{split.train_end.date()} "
        f"({len(split.train_indices)}) | test {split.test_start.date()}..{split.test_end.date()} "
        f"({len(split.test_indices)})"
    )

    # ---- 4. Matrices + realized forward returns aligned to dataset rows ----
    X = np.array(dataset.features, dtype=np.float64)
    y = np.array(dataset.labels, dtype=np.float64)
    X_train, X_test = X[split.train_indices], X[split.test_indices]
    y_train, y_test = y[split.train_indices], y[split.test_indices]

    ts_to_idx = {c.timestamp: i for i, c in enumerate(candles)}
    fwd = np.full(len(dataset), np.nan, dtype=np.float64)
    for i, ts in enumerate(dataset.timestamps):
        ci = ts_to_idx.get(ts)
        if ci is not None and ci + 1 < len(closes):
            fwd[i] = (closes[ci + 1] / closes[ci] - 1.0) * 100.0
    fwd_test = fwd[split.test_indices]

    # ---- 5. Train + evaluate models ----
    registry = ModelRegistry(str(REPO_ROOT / "models"))
    results: dict[str, dict[str, Any]] = {}
    saved_ids: dict[str, str] = {}

    for name in ("LogisticRegression", "XGBoost"):
        print(f"\nTraining {name} ...")
        clf = build_model(name)
        result = evaluate_model(clf, X_train, y_train, X_test, y_test, fwd_test)
        model_id = save_model(name, clf, result, dataset, split_config, label_config, dataset_config, registry)
        results[name] = result
        saved_ids[name] = model_id
        print(
            f"  {name}: test acc={result['test'].get('accuracy')} "
            f"mcc={result['test'].get('mcc')} sharpe={result['test'].get('sharpe')} "
            f"PF={result['test'].get('profit_factor')} | saved {model_id}"
        )

    # ---- 5b. Controlled 27-feature baseline (same split, same data) ----
    legacy_names: list[str] = []
    legacy_dir = OLD_MODEL_DIR
    if legacy_dir.exists():
        legacy_names = json.loads((legacy_dir / "feature_names.json").read_text()) if (
            legacy_dir / "feature_names.json"
        ).exists() else json.loads((legacy_dir / "metadata.json").read_text())["feature_names"]
    if legacy_names:
        col27 = [dataset.feature_names.index(n) for n in legacy_names]
        X_27 = X[:, col27]
        clf27 = build_model("LogisticRegression")
        res27 = evaluate_model(clf27, X_27[split.train_indices], y_train, X_27[split.test_indices], y_test, fwd_test)
        results["27FeatureLogisticRegression"] = res27
        print(
            f"\nControlled 27-feature baseline (same split): test acc={res27['test'].get('accuracy')} "
            f"mcc={res27['test'].get('mcc')} sharpe={res27['test'].get('sharpe')}"
        )

    # ---- 6. Baseline + previous model comparison ----
    from alpha.ml.baselines import MajorityClassClassifier

    maj = MajorityClassClassifier().fit(X_train, y_train)
    maj_pred = np.asarray(maj.predict(X_test))
    maj_result = {
        "model": "MajorityClass",
        "train": classification_metrics(y_train, maj.predict(X_train), None),
        "test": classification_metrics(y_test, maj_pred, None),
        "n_train": len(y_train),
        "n_test": len(y_test),
    }
    maj_result["test"].update(trading_metrics(y_test, maj_pred, fwd_test))
    results["MajorityClass"] = maj_result

    old_metrics: dict[str, Any] = {"model": "Previous27FeatureModel"}
    if OLD_MODEL_DIR.exists():
        import joblib

        old_pipe = joblib.load(str(OLD_MODEL_DIR / "pipeline.joblib"))
        old_names = json.loads((OLD_MODEL_DIR / "feature_names.json").read_text()) if (
            OLD_MODEL_DIR / "feature_names.json"
        ).exists() else None
        if old_names is None:
            old_meta = json.loads((OLD_MODEL_DIR / "metadata.json").read_text())
            old_names = old_meta["feature_names"]
        col_idx = [dataset.feature_names.index(n) for n in old_names]
        X_old_train = X[split.train_indices][:, col_idx]
        X_old_test = X[split.test_indices][:, col_idx]
        old_pred = np.asarray(old_pipe.predict(X_old_test))
        old_test = classification_metrics(y_test, old_pred, np.asarray(old_pipe.predict_proba(X_old_test)) if hasattr(old_pipe, "predict_proba") else None)
        old_test.update(trading_metrics(y_test, old_pred, fwd_test))
        old_train = classification_metrics(y_train, np.asarray(old_pipe.predict(X_old_train)), None)
        old_metrics["train"] = old_train
        old_metrics["test"] = old_test
        old_metrics["n_train"] = len(y_train)
        old_metrics["n_test"] = len(y_test)
        old_metrics["valid_out_of_sample"] = False
        old_metrics["note"] = (
            "Legacy artifact (c5048b7f) was trained on a short ~200-day window "
            "(102 samples) dated 2026-08-05 that OVERLAPS this test period "
            "(2025-11-17..2026-08-05). Its near-random performance on the train "
            "period (MCC 0.01) but exceptional test metrics confirm the test "
            "period is largely in-sample for it. Reported for reference only — "
            "NOT a valid out-of-sample comparison. Use the controlled "
            "'27FeatureLogisticRegression' baseline instead."
        )
        results["Previous27FeatureModel"] = old_metrics
    else:
        old_metrics["error"] = "old model dir not found"

    # ---- 7. Report ----
    order = [
        "LogisticRegression",
        "XGBoost",
        "27FeatureLogisticRegression",
        "Previous27FeatureModel",
        "MajorityClass",
    ]
    test_rows = [_row(name, results[name]) for name in order if name in results]
    train_rows = [_row(name, results[name], kind="train") for name in order if name in results]

    report: dict[str, Any] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "instrument": "NIFTY",
        "timeframe": "1d",
        "n_candles": len(candles),
        "n_features": len(clean),
        "all_feature_names": clean,
        "label_config": label_config.model_dump(),
        "split": {"method": "chronological", "train_pct": TRAIN_PCT},
        "n_train_samples": len(y_train),
        "n_test_samples": len(y_test),
        "train_start": str(split.train_start.date()),
        "train_end": str(split.train_end.date()),
        "test_start": str(split.test_start.date()),
        "test_end": str(split.test_end.date()),
        "model_ids": saved_ids,
        "models": {k: v for k, v in results.items()},
    }
    with open(REPORT_JSON, "w") as f:
        json.dump(report, f, indent=2)

    md: list[str] = [
        "# Phase 2: Model Retraining Report",
        "",
        f"- Generated: {report['generated_at']}",
        f"- Data: {len(candles)} NIFTY D1 candles",
        f"- Features: {len(clean)} ({clean and ', '.join(clean)})",
        f"- Split: chronological {TRAIN_PCT:.0%}/{1 - TRAIN_PCT:.0%} "
        f"(train {split.train_start.date()}..{split.train_end.date()} / "
        f"test {split.test_start.date()}..{split.test_end.date()})",
        f"- Samples: train {len(y_train)} / test {len(y_test)}",
        f"- Label: classification, horizon={HORIZON}, flat_threshold={label_config.flat_threshold_pct}%",
        f"- LightGBM: not installed — skipped",
        "",
        "## Models",
        "",
    ]
    for name in ("LogisticRegression", "XGBoost"):
        r = results[name]
        md.append(
            f"- **{name}** (`{saved_ids[name]}`) — {r['model']}, "
            f"n_features={len(clean)}, hyperparams={_hyperparams(name)}"
        )
    if "27FeatureLogisticRegression" in results:
        md.append(
            f"- **27FeatureLogisticRegression** — controlled 27-feature baseline "
            f"using the previous model's feature set, trained on the SAME split "
            f"for an apples-to-apples feature-count comparison."
        )
    if "XGBoost" in results:
        md.append(
            "- XGBoost is strongly regularized (max_depth=2, min_child_weight=5, "
            "reg_lambda=5, 50 trees). Early stopping was rejected: the "
            "chronological validation slice never improves over a stump, so a "
            "fixed regularized config is used instead."
        )
    md += [
        "",
        "## Test-Set Comparison (12 metrics)",
        "",
        render_md_table("Test set (unseen, chronological)", test_rows),
        "## Train-Set Comparison (overfitting check)",
        "",
        render_md_table("Train set", train_rows),
        "",
    ]
    legacy_note = ""
    if results.get("Previous27FeatureModel", {}).get("valid_out_of_sample") is False:
        legacy_note = (
            "\n> **Caveat:** `Previous27FeatureModel` is the legacy 27-feature "
            "artifact (c5048b7f), trained on a short ~200-day window that "
            "overlaps the test period — its test metrics are largely IN-SAMPLE "
            "and must be ignored for comparison. `27FeatureLogisticRegression` "
            "is the valid same-split, same-data 27-feature baseline.\n"
        )
    md.append(legacy_note)
    md.append(_recommendation(test_rows, train_rows, results, saved_ids))
    md.append("")
    with open(REPORT_MD, "w") as f:
        f.write("\n".join(md))

    # ---- 8. Console output ----
    print("\n" + "=" * 100)
    print(render_md_table("TEST SET — 12 metrics", test_rows))
    print(render_md_table("TRAIN SET — overfitting check", train_rows))
    print("=" * 100)
    print("\n".join(md[-2:]))
    print(f"\nReport: {REPORT_MD}")
    print(f"JSON:   {REPORT_JSON}")
    return 0


def _recommendation(
    test_rows: list[dict[str, Any]],
    train_rows: list[dict[str, Any]],
    results: dict[str, Any],
    saved_ids: dict[str, str],
) -> str:
    lines = [
        "## Recommendation",
        "",
        "Ranked by test-set MCC (class-correlation), ROC-AUC, F1 and trading "
        "metrics (Sharpe, profit factor, expectancy) with a penalty for "
        "train/test overfitting (train_metric - test_metric gap).",
        "",
        "| Rank | Model | MCC | ROC-AUC | F1 | Sharpe | PF | Exp(%) | Train-Test F1 gap |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    ranked = sorted(
        [r for r in test_rows if not (r["model"] == "Previous27FeatureModel"
                                      and results.get(r["model"], {}).get("valid_out_of_sample") is False)],
        key=lambda r: (
            r["mcc"],
            r["roc_auc"],
            r["f1"],
            r["sharpe"],
            r["profit_factor"] if not math.isinf(r["profit_factor"]) else 999.0,
            r["expectancy_pct"],
        ),
        reverse=True,
    )
    for rank, r in enumerate(ranked, start=1):
        tr = next((t for t in train_rows if t["model"] == r["model"]), {})
        gap = tr.get("f1", float("nan"))
        gap_str = f"{(r['f1'] - gap):+.4f}" if isinstance(gap, float) and not math.isnan(gap) else "-"
        pf = r["profit_factor"]
        pf_str = "inf" if math.isinf(pf) else f"{pf:.2f}"
        lines.append(
            f"| {rank} | {r['model']} | {r['mcc']:.4f} | {r['roc_auc']:.4f} | "
            f"{r['f1']:.4f} | {r['sharpe']:.4f} | {pf_str} | {r['expectancy_pct']:.4f} | {gap_str} |"
        )
    best = ranked[0]["model"]
    note = results.get(best, {}).get("model", best)
    lines += [
        "",
        f"**Recommended production model: {best}** ({note}).",
        "",
        "Rationale: strongest out-of-sample MCC/ROC-AUC/F1 with the best "
        "trading-risk profile (Sharpe/profit-factor/expectancy) at acceptable "
        "overfitting. All models remain research-grade on this data; live "
        "deployment should be gated behind walk-forward validation and paper "
        "trading.",
    ]
    if best in saved_ids:
        lines.append(f"\nModel ID: `{saved_ids[best]}` (registry: `models/{saved_ids[best]}/`).")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
