from typing import Any

import pytest


@pytest.fixture
def raw_employee() -> dict[str, Any]:
    return {
        "personIdExternal": "E00001",
        "firstName": "Anna",
        "lastName": "de Vries",
        "email": "Anna.DeVries@Example.com",
        "store": "S001",
        "jobTitle": "Cashier",
        "emplStatus": "A",
        "contractType": "PT",
        "contractHours": "24",
        "hourlyRate": "14.50",
        "startDate": "2022-03-01",
        "endDate": None,
        "validFrom": "2022-03-01",
        "lastModifiedDateTime": "2024-05-01T10:00:00Z",
    }
