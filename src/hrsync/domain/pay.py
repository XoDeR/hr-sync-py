from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

AMSTERDAM = ZoneInfo("Europe/Amsterdam")
UTC = ZoneInfo("UTC")
_CENT = Decimal("0.01")


def weekly_gross(hourly_rate: Decimal, hours: Decimal) -> Decimal:
    """Gross weekly pay, rounded to the cent (half up)."""
    if hourly_rate < 0 or hours < 0:
        raise ValueError("rate and hours must be non-negative")
    return (hourly_rate * hours).quantize(_CENT, rounding=ROUND_HALF_UP)


def shift_hours(start: datetime, end: datetime) -> Decimal:
    """Real elapsed hours of a shift given local Amsterdam wall-clock times.

    Naive datetimes are interpreted as Amsterdam local time. Elapsed time is computed
    in UTC, so a night shift across the DST switch gets the extra/missing hour right.
    """
    s = start if start.tzinfo else start.replace(tzinfo=AMSTERDAM)
    e = end if end.tzinfo else end.replace(tzinfo=AMSTERDAM)
    seconds = (e.astimezone(UTC) - s.astimezone(UTC)).total_seconds()
    if seconds < 0:
        raise ValueError("shift ends before it starts")
    return (Decimal(str(seconds)) / Decimal(3600)).quantize(_CENT, rounding=ROUND_HALF_UP)
