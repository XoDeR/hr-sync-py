from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from hrsync.domain.enums import ContractType, EmploymentStatus


@dataclass(frozen=True, slots=True)
class Employee:
    employee_id: str
    valid_from: date
    first_name: str
    last_name: str
    email: str
    store_id: str
    role: str
    status: EmploymentStatus
    contract_type: ContractType
    contract_hours: Decimal
    hourly_rate: Decimal
    start_date: date
    end_date: date | None
    last_modified: datetime


@dataclass(slots=True)
class RunStats:
    run_id: str
    mode: str
    extracted: int = 0
    loaded: int = 0
    rejected: int = 0
    pushed: int = 0
    failed: int = 0
    changed_ids: list[str] = field(default_factory=list)
    rejects: list[dict[str, object]] = field(default_factory=list)

    def reconciles(self) -> bool:
        """Every extracted record must be either loaded or rejected."""
        return self.extracted == self.loaded + self.rejected