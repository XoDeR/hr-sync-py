from copy import deepcopy
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from hrsync.domain.enums import ContractType, EmploymentStatus
from hrsync.domain.models import SfEmployee


def test_valid_record_maps_aliases_and_lowercases_email(raw_employee: dict[str, Any]) -> None:
    emp = SfEmployee.model_validate(raw_employee)
    assert emp.employee_id == "E00001"
    assert emp.email == "anna.devries@example.com"
    assert emp.status is EmploymentStatus.ACTIVE
    assert emp.contract_type is ContractType.PART_TIME
    assert emp.contract_hours == Decimal("24")


def test_raw_record_not_mutated(raw_employee: dict[str, Any]) -> None:
    before = deepcopy(raw_employee)
    SfEmployee.model_validate(raw_employee)
    assert raw_employee == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("contractHours", "41"),
        ("contractHours", "-1"),
        ("email", "not-an-email"),
        ("emplStatus", "X"),
        ("contractType", "??"),
        ("startDate", "2022-13-45"),
        ("personIdExternal", ""),
        ("lastModifiedDateTime", "2024-05-01T10:00:00"),  # naive timestamp
        ("hourlyRate", "-3"),
    ],
)
def test_invalid_values_rejected(raw_employee: dict[str, Any], field: str, value: str) -> None:
    raw_employee[field] = value
    with pytest.raises(ValidationError):
        SfEmployee.model_validate(raw_employee)


def test_missing_required_field(raw_employee: dict[str, Any]) -> None:
    del raw_employee["store"]
    with pytest.raises(ValidationError):
        SfEmployee.model_validate(raw_employee)


def test_end_before_start_rejected(raw_employee: dict[str, Any]) -> None:
    raw_employee["endDate"] = "2021-01-01"
    with pytest.raises(ValidationError):
        SfEmployee.model_validate(raw_employee)


@pytest.mark.parametrize("hours", ["0", "40"])
def test_hours_boundaries_ok(raw_employee: dict[str, Any], hours: str) -> None:
    raw_employee["contractHours"] = hours
    assert SfEmployee.model_validate(raw_employee).contract_hours == Decimal(hours)


def test_to_employee_is_frozen(raw_employee: dict[str, Any]) -> None:
    emp = SfEmployee.model_validate(raw_employee).to_employee()
    with pytest.raises(AttributeError):
        emp.store_id = "S999"  # type: ignore[misc]
