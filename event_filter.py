"""News & Event Filter — adjusts signal confidence based on market events.

Filters:
- RBI monetary policy (6/year)
- CPI/IEA inflation data (monthly)
- Fed FOMC meetings (8/year)
- Nifty/BankNifty weekly expiry (Thursday)
- Monthly expiry (last Thursday)
- Budget, holidays
"""

import logging
from datetime import datetime, timedelta, date
from calendar import monthrange

logger = logging.getLogger(__name__)

IST_OFFSET = timedelta(hours=5, minutes=30)

WEEKLY_EXPIRY = {
    0: "Nifty & BankNifty Weekly Expiry",
}

FED_MEETINGS_2025 = [
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18",
    "2025-07-30", "2025-09-17", "2025-11-05", "2025-12-17",
]
FED_MEETINGS_2026 = [
    "2026-01-28", "2026-03-18", "2026-05-06", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-11-04", "2026-12-16",
]

FED_MEETINGS = FED_MEETINGS_2025 + FED_MEETINGS_2026

RBI_DATES_2025 = [
    "2025-02-07", "2025-04-09", "2025-06-06",
    "2025-08-08", "2025-10-09", "2025-12-06",
]
RBI_DATES_2026 = [
    "2026-02-06", "2026-04-08", "2026-06-05",
    "2026-08-07", "2026-10-08", "2026-12-04",
]

RBI_DATES = RBI_DATES_2025 + RBI_DATES_2026

MAJOR_HOLIDAYS_2025 = [
    "2025-01-26", "2025-03-14", "2025-03-31", "2025-04-10",
    "2025-04-14", "2025-05-01", "2025-08-15", "2025-10-02",
    "2025-10-22", "2025-11-05", "2025-12-25",
]
MAJOR_HOLIDAYS_2026 = [
    "2026-01-26", "2026-03-03", "2026-03-20", "2026-03-31",
    "2026-04-10", "2026-04-14", "2026-05-01", "2026-08-15",
    "2026-10-02", "2026-11-12", "2026-11-20", "2026-12-25",
]

MAJOR_HOLIDAYS = MAJOR_HOLIDAYS_2025 + MAJOR_HOLIDAYS_2026


def _last_thursday_of_month(d):
    """Return last Thursday's date for given month/year."""
    last_day = monthrange(d.year, d.month)[1]
    dt = date(d.year, d.month, last_day)
    offset = (dt.weekday() - 3) % 7
    return dt - timedelta(days=offset)


def _nse_weekly_expiry(d):
    """Return weekly expiry date (Thursday) for the week containing d."""
    days_since_thu = (d.weekday() - 3) % 7
    thu = d - timedelta(days=days_since_thu)
    if (thu - d).days > 3:
        thu += timedelta(days=7)
    return thu


def get_upcoming_events(dt=None, lookahead_days=3):
    """Return list of events within lookahead window from dt.

    Each event: {type, name, date, severity, penalty, desc}.
    """
    if dt is None:
        dt = datetime.now().astimezone()
    if hasattr(dt, "date"):
        today = dt.date()
    else:
        today = dt

    window_end = today + timedelta(days=lookahead_days)
    events = []
    seen = set()

    # Weekly expiry (Thursday)
    thu = _nse_weekly_expiry(today)
    if today <= thu <= window_end:
        key = f"expiry_weekly_{thu}"
        if key not in seen:
            seen.add(key)
            events.append({
                "type": "expiry",
                "name": "Nifty & BankNifty Weekly Expiry",
                "date": thu.isoformat(),
                "severity": "medium",
                "penalty": 0.85,
                "desc": "Weekly expiry — high volatility likely",
            })
    next_thu = thu + timedelta(days=7)
    if today <= next_thu <= window_end:
        key = f"expiry_weekly_{next_thu}"
        if key not in seen:
            seen.add(key)
            events.append({
                "type": "expiry",
                "name": "Nifty & BankNifty Weekly Expiry",
                "date": next_thu.isoformat(),
                "severity": "medium",
                "penalty": 0.85,
                "desc": "Weekly expiry — high volatility likely",
            })

    # Monthly expiry (last Thursday)
    mth = _last_thursday_of_month(today)
    if today <= mth <= window_end:
        key = f"expiry_monthly_{mth}"
        if key not in seen:
            seen.add(key)
            events.append({
                "type": "expiry",
                "name": "Monthly Expiry",
                "date": mth.isoformat(),
                "severity": "high",
                "penalty": 0.70,
                "desc": "Monthly expiry — very high volatility",
            })

    # Fed FOMC
    for d_str in FED_MEETINGS:
        ed = date.fromisoformat(d_str)
        if today <= ed <= window_end:
            key = f"fed_{d_str}"
            if key not in seen:
                seen.add(key)
                events.append({
                    "type": "monetary_policy",
                    "name": "FOMC Meeting",
                    "date": d_str,
                    "severity": "high",
                    "penalty": 0.65,
                    "desc": "Fed interest rate decision — major market impact",
                })

    # RBI policy
    for d_str in RBI_DATES:
        ed = date.fromisoformat(d_str)
        if today <= ed <= window_end:
            key = f"rbi_{d_str}"
            if key not in seen:
                seen.add(key)
                events.append({
                    "type": "monetary_policy",
                    "name": "RBI Monetary Policy",
                    "date": d_str,
                    "severity": "high",
                    "penalty": 0.70,
                    "desc": "RBI rate decision — impacts rupee, bonds, equities",
                })

    # Major holidays (market closed or low volume)
    for d_str in MAJOR_HOLIDAYS:
        ed = date.fromisoformat(d_str)
        if today <= ed <= window_end:
            key = f"holiday_{d_str}"
            if key not in seen:
                seen.add(key)
                events.append({
                    "type": "holiday",
                    "name": "Market Holiday",
                    "date": d_str,
                    "severity": "low",
                    "penalty": 0.90,
                    "desc": "Holiday — low volumes, erratic moves possible",
                })

    events.sort(key=lambda e: e["date"])
    return events


def compute_event_penalty(events):
    """Aggregate penalty from all active events.

    Returns multiplier (0-1) where 1 = no penalty, 0 = full block.
    """
    if not events:
        return 1.0
    penalty = 1.0
    for e in events:
        penalty *= e.get("penalty", 1.0)
    return max(penalty, 0.40)


def apply_event_filter(confidence, events):
    """Apply event-based penalty to confidence score.

    Returns (adjusted_confidence, reasons).
    """
    if not events:
        return confidence, []
    penalty = compute_event_penalty(events)
    adjusted = round(confidence * penalty, 1)
    reasons = []
    for e in events:
        diff_days = (date.fromisoformat(e["date"]) - datetime.now().astimezone().date()).days
        label = "TODAY" if diff_days == 0 else f"in {diff_days}d"
        reasons.append(f"\u26a0\ufe0f {e['name']} ({label})")
    if adjusted < confidence:
        reasons.append(f"\u26a0\ufe0f Event penalty: {confidence:.0f}% \u2192 {adjusted:.0f}%")
    return adjusted, reasons


if __name__ == "__main__":
    import json
    now = datetime.now()
    events = get_upcoming_events(now, lookahead_days=5)
    print(f"Upcoming events from {now.date()}:\n")
    if events:
        for e in events:
            print(f"  [{e['severity'].upper()}] {e['name']} — {e['date']}")
            print(f"         {e['desc']}")
            print(f"         Confidence penalty: {e['penalty']:.0%}")
        adj, reasons = apply_event_filter(85.0, events)
        print(f"\n  Original confidence: 85.0%")
        print(f"  Adjusted confidence: {adj:.1f}%")
        for r in reasons:
            print(f"    {r}")
    else:
        print("  No events in window")
