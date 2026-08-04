"""Walk-forward validation for Project Alpha."""

import os, sys, logging, json
import numpy as np
import pandas as pd
import xgboost as xgb
import warnings
warnings.filterwarnings("ignore")

from alpha.data import fetch_historical_candles, compute_features, prepare_training_data
from alpha.labeler import generate_labels, label_summary
from alpha.validator import evaluate_model

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")


def walk_forward(config=None):
    if config is None:
        config = {
            "period": "4mo", "interval": "15m",
            "sl_pct": 0.3, "tp_pct": 0.6, "lookahead": 6,
            "num_folds": 5, "num_classes": 3,
            "xgb_params": {
                "n_estimators": 200, "max_depth": 5,
                "learning_rate": 0.05, "subsample": 0.8,
                "colsample_bytree": 0.8, "min_child_weight": 3,
                "gamma": 0.1, "random_state": 42,
                "eval_metric": "mlogloss",
            },
        }

    print("=" * 60)
    print("  WALK-FORWARD VALIDATION")
    print("=" * 60 + "\n")

    df = fetch_historical_candles(config["period"], config["interval"])
    if df is None or len(df) < 200:
        print("  ERROR: Insufficient data")
        return None
    print(f"  Total data: {len(df)} candles")

    features = compute_features(df)
    if features is None or len(features) < 100:
        print("  ERROR: Feature computation failed")
        return None

    labels = generate_labels(df, sl_pct=config["sl_pct"],
                             tp_pct=config["tp_pct"],
                             lookahead=config["lookahead"])
    label_summary(labels)

    X, y = prepare_training_data(features, labels)
    if len(X) < 100:
        print("  ERROR: Not enough labeled samples")
        return None

    X = X.replace([np.inf, -np.inf], 0).fillna(0).reset_index(drop=True)
    y = y.reset_index(drop=True)

    n = len(X)
    num_folds = config["num_folds"]
    fold_size = n // (num_folds + 1)
    if fold_size < 20:
        print("  ERROR: Too few samples per fold")
        return None

    fold_results = []
    all_importances = []
    params = config["xgb_params"].copy()
    params["objective"] = "multi:softprob"
    params["num_class"] = config["num_classes"]

    print(f"\n  Running {num_folds} folds ({fold_size} test samples/fold)...\n")

    for fold in range(num_folds):
        test_start = (fold + 1) * fold_size
        test_end = n if fold == num_folds - 1 else test_start + fold_size

        train_end = test_start
        train_start = 0

        X_train = X.iloc[train_start:train_end]
        y_train = y.iloc[train_start:train_end]
        X_test = X.iloc[test_start:test_end]
        y_test = y.iloc[test_start:test_end]

        if len(X_train) < 30 or len(X_test) < 10:
            print(f"  Fold {fold+1}: SKIP (train={len(X_train)}, test={len(X_test)})")
            continue

        model = xgb.XGBClassifier(**params)
        model.fit(X_train, y_train, verbose=False)

        _y_pred = model.predict(X_test)
        _acc = (y_test == _y_pred).mean()
        metrics = {"accuracy": float(_acc)}
        print(f"  {_acc:.2%}", end="")
        metrics["fold"] = fold + 1
        metrics["train_size"] = len(X_train)
        metrics["test_size"] = len(X_test)
        fold_results.append(metrics)

        if hasattr(model, "feature_importances_"):
            imp = sorted(zip(X.columns, model.feature_importances_),
                        key=lambda x: x[1], reverse=True)
            all_importances.append(dict(imp[:15]))

        print(f"  Fold {fold+1}: train={len(X_train)} test={len(X_test)}  acc={_acc:.2%}")

    if not fold_results:
        print("  No folds completed")
        return None

    print("\n" + "=" * 60)
    print("  AGGREGATED RESULTS")
    print("=" * 60)

    accs = [r["accuracy"] for r in fold_results if "accuracy" in r]
    precisions = [r.get("precision", {}).get("weighted", 0) for r in fold_results]
    recalls = [r.get("recall", {}).get("weighted", 0) for r in fold_results]

    summary = {
        "num_folds": len(fold_results),
        "accuracy_mean": float(np.mean(accs)) if accs else 0,
        "accuracy_std": float(np.std(accs)) if accs else 0,
        "accuracy_min": float(np.min(accs)) if accs else 0,
        "accuracy_max": float(np.max(accs)) if accs else 0,
        "precision_mean": float(np.mean(precisions)) if precisions else 0,
        "recall_mean": float(np.mean(recalls)) if recalls else 0,
        "fold_results": fold_results,
    }

    print()
    for k in ["accuracy_mean", "accuracy_min", "accuracy_max", "precision_mean", "recall_mean"]:
        print(f"  {k:<20s} {summary[k]:.2%}")

    if all_importances:
        top_features = {}
        for imp_dict in all_importances:
            for name, score in imp_dict.items():
                top_features[name] = top_features.get(name, 0) + score
        top_features = sorted(top_features.items(), key=lambda x: x[1], reverse=True)[:10]
        print(f"\n  Top Features:")
        for name, score in top_features:
            print(f"    {name:<25s} {score/len(all_importances):.4f}")

    os.makedirs(MODELS_DIR, exist_ok=True)
    path = os.path.join(MODELS_DIR, "walkforward_results.json")
    with open(path, "w") as f:
        json.dump(summary, f, indent=2, default=str)
    print(f"\n  Saved: {path}")
    print(f"\n  {'='*60}")
    print(f"  WALK-FORWARD COMPLETE")
    print(f"  {'='*60}")

    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    walk_forward()
