"""Reconcile the SF export against the hub table with a pandas outer merge."""

from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any

import pandas as pd
from pydantic import BaseModel, computed_field

from hrsync.domain.records import Employee
from hrsync.etl.pipeline import transform


class HoursMismatch(BaseModel):
    employee_id: str
    sf_hours: str
    hub_hours: str


class ReconciliationReport(BaseModel):
    sf_count: int
    hub_count: int
    invalid_in_source: int  # failed validation, so expected to be absent from the hub
    missing_in_hub: list[str]
    missing_in_sf: list[str]
    hours_mismatch: list[HoursMismatch]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def differences(self) -> int:
        return len(self.missing_in_hub) + len(self.missing_in_sf) + len(self.hours_mismatch)


def _frame(employees: Sequence[Employee], hours_col: str) -> pd.DataFrame:
    rows = [{"employee_id": e.employee_id, hours_col: e.contract_hours} for e in employees]
    return pd.DataFrame(rows, columns=["employee_id", hours_col])


def reconcile(
    sf_records: Iterable[dict[str, Any]], hub_employees: Sequence[Employee]
) -> ReconciliationReport:
    invalid: list[dict[str, Any]] = []
    sf_employees = list(transform(sf_records, invalid))
    sf_df = _frame(sf_employees, "sf_hours")
    hub_df = _frame(hub_employees, "hub_hours")
    merged = sf_df.merge(hub_df, on="employee_id", how="outer", indicator=True)

    missing_in_hub = merged.loc[merged["_merge"] == "left_only", "employee_id"]
    missing_in_sf = merged.loc[merged["_merge"] == "right_only", "employee_id"]
    both = merged.loc[merged["_merge"] == "both"]
    differing = both.loc[
        [Decimal(a) != Decimal(b) for a, b in zip(both["sf_hours"], both["hub_hours"], strict=True)]
    ]
    return ReconciliationReport(
        sf_count=len(sf_employees),
        hub_count=len(hub_employees),
        invalid_in_source=len(invalid),
        missing_in_hub=sorted(missing_in_hub),
        missing_in_sf=sorted(missing_in_sf),
        hours_mismatch=[
            HoursMismatch(
                employee_id=r.employee_id, sf_hours=str(r.sf_hours), hub_hours=str(r.hub_hours)
            )
            for r in differing.itertuples()
        ],
    )
