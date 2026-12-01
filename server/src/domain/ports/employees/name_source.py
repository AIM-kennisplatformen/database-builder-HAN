"""Find employee profiles beyond the active employee synchronization scope."""

from typing import Protocol

from domain.models.employee import Employee


class EmployeeNameSource(Protocol):
    async def find_employees(self, name: str) -> list[Employee]:
        """Return all exact normalized full-name matches, including inactive users."""
        ...
