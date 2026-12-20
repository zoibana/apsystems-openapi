"""Pure helpers for the EMA polling and sensor logic."""
from datetime import datetime
import math


def numeric(value):
    """Parse a finite API number; do not turn missing data into zero."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def last_number(series):
    for value in reversed(series or []):
        if (number := numeric(value)) is not None:
            return round(number, 2)
    return None


def lifetime_value(previous, raw):
    """Guard against transient missing, negative or decreasing counters."""
    value = numeric(raw)
    if value is None or value < 0:
        return previous
    return value if previous is None else max(previous, value)


def dc_channels(model):
    """Known quad inverters expose four independently monitored inputs."""
    model = str(model or "").strip().upper()
    return range(1, 5) if model.startswith(("QS", "QT", "YC1000")) else range(1, 3)


def ac_power_series(data):
    """Official minutely API calls the field ac_p; older payloads use ac_p1."""
    return data.get("ac_p") or data.get("ac_p1") or []


def summary_due(current: datetime, active: bool, day_finished: bool,
                last_summary: datetime | None, final_date):
    """Fetch at startup, during the solar window, and once after it closes."""
    return last_summary is None or active or (day_finished and final_date != current.date())
