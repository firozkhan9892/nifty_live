import pandas as pd
import numpy as np
from datetime import datetime, timedelta


def check_data_quality(df):
    if df is None or df.empty:
        return {"error": "No data", "passed": False}

    report = {}
    report["total_candles"] = len(df)
    report["date_range"] = f"{df['timestamp'].iloc[0].date()} to {df['timestamp'].iloc[-1].date()}"
    report["total_days"] = (df["timestamp"].iloc[-1] - df["timestamp"].iloc[0]).days

    nse_weekday_candles = df[df["timestamp"].dt.weekday < 5]
    unique_dates = nse_weekday_candles["timestamp"].dt.date.nunique()
    report["trading_days"] = unique_dates
    report["avg_candles_per_day"] = round(len(nse_weekday_candles) / max(unique_dates, 1), 1)

    gaps = []
    all_dates = sorted(nse_weekday_candles["timestamp"].dt.date.unique())
    for i in range(len(all_dates) - 1):
        d1, d2 = all_dates[i], all_dates[i + 1]
        gap_days = (d2 - d1).days
        if gap_days > 1:
            for missing in range(1, gap_days):
                missing_date = d1 + timedelta(days=missing)
                if missing_date.weekday() < 5:
                    gaps.append(str(missing_date))
    report["gaps"] = gaps
    report["gap_count"] = len(gaps)
    report["has_gaps"] = len(gaps) > 0

    ohlc_cols = ["open", "high", "low", "close"]
    sanity = []
    for col in ohlc_cols:
        bad = df[col].isna().sum() + (df[col] <= 0).sum()
        if bad > 0:
            sanity.append(f"{col}: {bad} invalid")
    bad_hl = (df["high"] < df["low"]).sum()
    if bad_hl > 0:
        sanity.append(f"high<low: {bad_hl} rows")
    bad_oc = ((df["open"] < df["low"]) | (df["open"] > df["high"])).sum()
    if bad_oc > 0:
        sanity.append(f"open outside range: {bad_oc} rows")
    bad_cc = ((df["close"] < df["low"]) | (df["close"] > df["high"])).sum()
    if bad_cc > 0:
        sanity.append(f"close outside range: {bad_cc} rows")
    report["sanity_issues"] = sanity
    report["has_sanity_issues"] = len(sanity) > 0
    report["passed"] = not report["has_gaps"] and not report["has_sanity_issues"]

    dupes = df["timestamp"].duplicated().sum()
    report["duplicate_candles"] = dupes

    volume_zero = (df["volume"] <= 0).sum()
    report["zero_volume_candles"] = volume_zero

    return report


def print_quality_report(report):
    print(f"  Date range     : {report.get('date_range', 'N/A')}")
    print(f"  Total candles  : {report.get('total_candles', 0)}")
    print(f"  Trading days   : {report.get('trading_days', 0)}")
    print(f"  Avg/day        : {report.get('avg_candles_per_day', 0)}")
    print(f"  Gaps found     : {report.get('gap_count', 0)}")
    if report.get("gaps"):
        gaps = report["gaps"]
        print(f"    {', '.join(gaps[:10])}{'...' if len(gaps) > 10 else ''}")
        if all(g.startswith("2024") or g.startswith("2025") or g.startswith("2026") for g in gaps):
            print(f"    (most gaps are market holidays/weekends)")
    print(f"  Duplicates     : {report.get('duplicate_candles', 0)}")
    zv = report.get('zero_volume_candles', 0)
    all_zero = zv == report.get('total_candles', 0)
    print(f"  Zero volume    : {zv} {'(expected for index data)' if all_zero else ''}")
    if report.get("sanity_issues"):
        print(f"  Sanity issues  : {'; '.join(report['sanity_issues'])}")
    else:
        print(f"  Sanity         : OK")
    print(f"  Data quality   : {'PASSED' if report.get('passed') else 'ISSUES FOUND'}")
