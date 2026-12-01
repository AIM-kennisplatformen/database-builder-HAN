"""Resolve workbook names while preserving ambiguity and source spelling."""

from domain.exceptions.employee_resolution_errors import EmployeeLookupUnavailable
from domain.models.employee import Employee
from domain.ports.employees.directory import EmployeeDirectory
from domain.ports.employees.name_source import EmployeeNameSource


def normalize_employee_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def employee_full_name(employee: Employee) -> str | None:
    if not employee.given_name or not employee.surname:
        return None
    return normalize_employee_name(f"{employee.given_name} {employee.surname}")


class EmployeeResolver:
    """Cache successful and unresolved name decisions for one workbook import."""

    def __init__(
        self, directory: EmployeeDirectory, source: EmployeeNameSource
    ) -> None:
        self._directory: EmployeeDirectory = directory
        self._source: EmployeeNameSource = source
        self._employees_by_name: dict[str, Employee | None] = {}
        self._statuses_by_name: dict[str, str] = {}

    def resolution_status(self, name: str) -> str:
        return self._statuses_by_name[normalize_employee_name(name)]

    async def resolve_employee(self, name: str) -> Employee | None:
        normalized_name = normalize_employee_name(name)
        if normalized_name in self._employees_by_name:
            return self._employees_by_name[normalized_name]
        matches = await self._directory.find_employees(normalized_name)
        if not matches:
            try:
                matches = await self._source.find_employees(normalized_name)
            except Exception as exc:
                raise EmployeeLookupUnavailable(
                    "Employee lookup is unavailable"
                ) from exc
        matches_by_id = {
            employee.id: employee
            for employee in matches
            if employee_full_name(employee) == normalized_name
        }
        employee = (
            next(iter(matches_by_id.values())) if len(matches_by_id) == 1 else None
        )
        self._employees_by_name[normalized_name] = employee
        status = "unmatched"
        if matches_by_id:
            status = "matched" if employee is not None else "ambiguous"
        self._statuses_by_name[normalized_name] = status
        return employee
