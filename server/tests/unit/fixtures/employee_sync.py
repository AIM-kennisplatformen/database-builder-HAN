from unittest.mock import MagicMock, create_autospec

import pytest

from domain.ports.employees.source import (
    EmployeeSource,
)
from domain.ports.employees.store import (
    EmployeeWriter,
)


@pytest.fixture
def source() -> MagicMock:
    return create_autospec(EmployeeSource, instance=True, spec_set=True)


@pytest.fixture
def writer() -> MagicMock:
    return create_autospec(EmployeeWriter, instance=True, spec_set=True)
