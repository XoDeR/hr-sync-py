from enum import StrEnum


class EmploymentStatus(StrEnum):
    ACTIVE = "active"
    TERMINATED = "terminated"
    LEAVE = "leave"


class ContractType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    ZERO_HOURS = "zero_hours"


class UserRole(StrEnum):
    HR_ADMIN = "hr_admin"
    STORE_MANAGER = "store_manager"


SF_STATUS_CODES: dict[str, EmploymentStatus] = {
    "A": EmploymentStatus.ACTIVE,
    "T": EmploymentStatus.TERMINATED,
    "L": EmploymentStatus.LEAVE,
}

SF_CONTRACT_CODES: dict[str, ContractType] = {
    "FT": ContractType.FULL_TIME,
    "PT": ContractType.PART_TIME,
    "ZH": ContractType.ZERO_HOURS,
}