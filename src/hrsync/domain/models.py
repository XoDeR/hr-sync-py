from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from hrsync.domain.enums import (
    SF_CONTRACT_CODES,
    SF_STATUS_CODES,
    ContractType,
    EmploymentStatus,
)
from hrsync.domain.records import Employee


class SfEmployee(BaseModel):
    """One employee as sent by SuccessFactors; validated, never trusted."""
    """SAP SuccessFactors, a cloud HR system (HCM, Human Capital Management) sold by SAP"""
    """SuccessFactors is the upstream source. It sends employee data to hr-sync-py"""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    employee_id: Annotated[str, Field(alias="personIdExternal", min_length=1)]
    first_name: Annotated[str, Field(alias="firstName", min_length=1)]
    last_name: Annotated[str, Field(alias="lastName", min_length=1)]
    email: Annotated[EmailStr, Field(alias="email")]
    store_id: Annotated[str, Field(alias="store", min_length=1)]
    role: Annotated[str, Field(alias="jobTitle", min_length=1)]
    status: Annotated[EmploymentStatus, Field(alias="emplStatus")]
    contract_type: Annotated[ContractType, Field(alias="contractType")]
    contract_hours: Annotated[Decimal, Field(alias="contractHours", ge=0, le=40)]
    hourly_rate: Annotated[Decimal, Field(alias="hourlyRate", ge=0)] = Decimal("0")
    start_date: Annotated[date, Field(alias="startDate")]
    end_date: Annotated[date | None, Field(alias="endDate")] = None
    valid_from: Annotated[date, Field(alias="validFrom")]
    last_modified: Annotated[AwareDatetime, Field(alias="lastModifiedDateTime")]

    @model_validator(mode="before")
    @classmethod
    def _map_codes(cls, data: Any) -> Any:
        """Translate SF codes (A/T/L, FT/PT/ZH); unknown codes are left to fail enum parsing."""
        if not isinstance(data, dict):
            return data
        mapped = dict(data)  # never mutate the raw record
        status = mapped.get("emplStatus")
        if isinstance(status, str) and status in SF_STATUS_CODES:
            mapped["emplStatus"] = SF_STATUS_CODES[status]
        contract = mapped.get("contractType")
        if isinstance(contract, str) and contract in SF_CONTRACT_CODES:
            mapped["contractType"] = SF_CONTRACT_CODES[contract]
        return mapped

    @field_validator("email", mode="after")
    @classmethod
    def _lower_email(cls, v: str) -> str:
        return v.lower()

    @model_validator(mode="after")
    def _dates_consistent(self) -> "SfEmployee":
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date before start_date")
        return self

    def to_employee(self) -> Employee:
        return Employee(
            employee_id=self.employee_id,
            valid_from=self.valid_from,
            first_name=self.first_name,
            last_name=self.last_name,
            email=str(self.email),
            store_id=self.store_id,
            role=self.role,
            status=self.status,
            contract_type=self.contract_type,
            contract_hours=self.contract_hours,
            hourly_rate=self.hourly_rate,
            start_date=self.start_date,
            end_date=self.end_date,
            last_modified=self.last_modified,
        )


class EmployeeOut(BaseModel):
    """API response; sensitive fields (email, hourly_rate) only populated for allowed roles."""

    employee_id: str
    first_name: str
    last_name: str
    store_id: str
    role: str
    status: EmploymentStatus
    contract_type: ContractType
    contract_hours: Decimal
    start_date: date
    end_date: date | None
    last_modified: datetime
    email: str | None = None
    hourly_rate: Decimal | None = None
    