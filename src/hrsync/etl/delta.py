from datetime import datetime, timedelta

SOURCE = "sf"
OVERLAP = timedelta(minutes=10)


def since_from_watermark(watermark: datetime | None) -> datetime | None:
    """Where the next extract starts: the watermark minus an overlap for late/clock-skewed rows.

    Upserts are idempotent, so re-reading the overlap is harmless.
    """
    return None if watermark is None else watermark - OVERLAP


def advance_watermark(current: datetime | None, seen_max: datetime | None) -> datetime | None:
    """The new watermark: the newest source timestamp seen; never moves backwards."""
    if seen_max is None:
        return current
    if current is None:
        return seen_max
    return max(current, seen_max)