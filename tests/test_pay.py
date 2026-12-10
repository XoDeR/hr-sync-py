from datetime import datetime
from decimal import Decimal

import pytest

from hrsync.domain.pay import shift_hours, weekly_gross


@pytest.mark.parametrize(
    ("rate", "hours", "expected"),
    [
        ("14.50", "24", "348.00"),
        ("12.345", "10", "123.45"),
        ("10.005", "1", "10.01"),  # half-up, not banker's
        ("10.015", "1", "10.02"),
        ("0", "40", "0.00"),
    ],
)
def test_weekly_gross_rounding(rate: str, hours: str, expected: str) -> None:
    assert weekly_gross(Decimal(rate), Decimal(hours)) == Decimal(expected)


def test_weekly_gross_rejects_negative() -> None:
    with pytest.raises(ValueError):
        weekly_gross(Decimal("-1"), Decimal("1"))


def test_normal_shift() -> None:
    assert shift_hours(datetime(2024, 5, 1, 9), datetime(2024, 5, 1, 17)) == Decimal("8.00")


def test_dst_end_october_night_shift_has_extra_hour() -> None:
    # 2024-10-27: clocks go back 03:00 -> 02:00 in Amsterdam, so 22:00-06:00 is 9 hours.
    assert shift_hours(datetime(2024, 10, 26, 22), datetime(2024, 10, 27, 6)) == Decimal("9.00")


def test_dst_start_march_night_shift_loses_hour() -> None:
    # 2024-03-31: clocks go forward 02:00 -> 03:00, so 22:00-06:00 is 7 hours.
    assert shift_hours(datetime(2024, 3, 30, 22), datetime(2024, 3, 31, 6)) == Decimal("7.00")


def test_end_before_start_raises() -> None:
    with pytest.raises(ValueError):
        shift_hours(datetime(2024, 5, 1, 17), datetime(2024, 5, 1, 9))
