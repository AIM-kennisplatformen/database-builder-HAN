"""Read published employee identities used by workbook imports."""

from typing import Protocol

from domain.models.employee import Employee


class EmployeeDirectory(Protocol):
    async def find_employees(self, name: str) -> list[Employee]: ...

    async def get_employee(self, employee_id: str) -> Employee | None: ...
