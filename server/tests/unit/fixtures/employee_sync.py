from typing import cast
from unittest.mock import NonCallableMagicMock, create_autospec

import pytest

from domain.ports.employees.source import (
    EmployeeSource,
)
from domain.ports.employees.store import (
    EmployeeWriter,
)


@pytest.fixture
def source() -> NonCallableMagicMock:
    return cast(
        NonCallableMagicMock,
        create_autospec(EmployeeSource, instance=True, spec_set=True),
    )


@pytest.fixture
def writer() -> NonCallableMagicMock:
    return cast(
        NonCallableMagicMock,
        create_autospec(EmployeeWriter, instance=True, spec_set=True),
    )
