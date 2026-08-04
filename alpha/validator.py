"""Validation metrics for Project Alpha."""

import numpy as np
from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score, confusion_matrix, classification_report


def evaluate_model(model, X_test, y_test, class_names=None):
    """Compute and print validation metrics."""
    y_pred = model.predict(X_test)

    acc = accuracy_score(y_test, y_pred)

    try:
        prec = precision_score(y_test, y_pred, average="weighted", zero_division=0)
    except Exception:
        prec = 0.0
    try:
        rec = recall_score(y_test, y_pred, average="weighted", zero_division=0)
    except Exception:
        rec = 0.0
    try:
        f1 = f1_score(y_test, y_pred, average="weighted", zero_division=0)
    except Exception:
        f1 = 0.0

    cm = confusion_matrix(y_test, y_pred)

    print(f"  Accuracy:  {acc:.4f} ({acc*100:.2f}%)")
    print(f"  Precision: {prec:.4f}")
    print(f"  Recall:    {rec:.4f}")
    print(f"  F1-Score:  {f1:.4f}")
    print()
    print("  Confusion Matrix:")
    if class_names is None:
        class_names = ["SELL", "BUY", "NO_TRADE"]
    header = "  " + "".join(f"{n:>10s}" for n in class_names)
    print(header)
    for i, row_name in enumerate(class_names):
        row = f"  {row_name:<5s}"
        for j in range(len(class_names)):
            val = cm[i][j] if j < len(cm[i]) else 0
            row += f"{val:>10d}"
        print(row)

    print()
    print("  Classification Report:")
    report = classification_report(y_test, y_pred, target_names=class_names, zero_division=0)
    for line in report.split("\n"):
        if line.strip():
            print(f"  {line}")

    return {
        "accuracy": round(acc, 4),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "confusion_matrix": cm.tolist() if hasattr(cm, "tolist") else cm,
    }
