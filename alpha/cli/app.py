"""CLI entry point for Project Alpha.

Usage:
    python -m alpha.cli.app train
    python -m alpha.cli.app train --period 1y --sl 0.5 --tp 1.0 --lookahead 8
    python -m alpha.cli.app evaluate
"""

import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

import argparse, sys, logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)


def main():
    parser = argparse.ArgumentParser(
        description="Project Alpha — Auto-training engine for Nifty signals"
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # train
    train_parser = subparsers.add_parser("train", help="Train ML model")
    train_parser.add_argument("--period", default="6mo", help="Historical data period (default: 6mo)")
    train_parser.add_argument("--interval", default="15m", help="Candle interval (default: 15m)")
    train_parser.add_argument("--sl", type=float, default=0.3, help="Stop-loss %% (default: 0.3)")
    train_parser.add_argument("--tp", type=float, default=0.6, help="Target profit %% (default: 0.6)")
    train_parser.add_argument("--lookahead", type=int, default=6, help="Lookahead candles (default: 6)")

    # evaluate
    eval_parser = subparsers.add_parser("evaluate", help="Evaluate trained model")
    eval_parser.add_argument("--model", default=None, help="Path to model file")

    # walkforward
    wf_parser = subparsers.add_parser("walkforward", help="Walk-forward validation")
    wf_parser.add_argument("--period", default="4mo", help="Historical data period (default: 4mo)")
    wf_parser.add_argument("--interval", default="15m", help="Candle interval (default: 15m)")
    wf_parser.add_argument("--folds", type=int, default=5, help="Number of folds (default: 5)")
    wf_parser.add_argument("--sl", type=float, default=0.3, help="SL %% (default: 0.3)")
    wf_parser.add_argument("--tp", type=float, default=0.6, help="TP %% (default: 0.6)")
    wf_parser.add_argument("--lookahead", type=int, default=6, help="Lookahead candles (default: 6)")

    args = parser.parse_args()

    if args.command == "train":
        from alpha.trainer import train, TRAIN_CONFIG
        config = TRAIN_CONFIG.copy()
        config["period"] = args.period
        config["interval"] = args.interval
        config["sl_pct"] = args.sl
        config["tp_pct"] = args.tp
        config["lookahead"] = args.lookahead
        train(config)

    elif args.command == "evaluate":
        from alpha.validator import evaluate_model
        from alpha.trainer import load_trained_model
        from alpha.data import fetch_historical_candles, compute_features, prepare_training_data
        from alpha.labeler import generate_labels
        from sklearn.model_selection import train_test_split

        model = load_trained_model(args.model)
        if model is None:
            print("  No trained model found. Run 'train' first.")
            sys.exit(1)

        print("  Fetching fresh data for evaluation...")
        df = fetch_historical_candles()
        if df is None:
            print("  ERROR: No data")
            sys.exit(1)
        features = compute_features(df)
        labels = generate_labels(df)
        X, y = prepare_training_data(features, labels)
        _, X_test, _, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y)
        print(f"  Evaluating on {len(X_test)} samples")
        evaluate_model(model, X_test, y_test)

    elif args.command == "walkforward":
        from alpha.walkforward import walk_forward
        config = {
            "period": args.period,
            "interval": args.interval,
            "sl_pct": args.sl,
            "tp_pct": args.tp,
            "lookahead": args.lookahead,
            "num_folds": args.folds,
            "num_classes": 3,
            "xgb_params": {
                "n_estimators": 200, "max_depth": 5,
                "learning_rate": 0.05, "subsample": 0.8,
                "colsample_bytree": 0.8, "min_child_weight": 3,
                "gamma": 0.1, "random_state": 42,
                "eval_metric": "mlogloss",
            },
        }
        walk_forward(config)

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
