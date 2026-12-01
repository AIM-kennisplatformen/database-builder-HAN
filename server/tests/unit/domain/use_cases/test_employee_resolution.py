from unittest.mock import create_autospec

import pytest

from domain.exceptions.employee_resolution_errors import EmployeeLookupUnavailable
from domain.models.employee import Employee
from domain.ports.employees.directory import EmployeeDirectory
from domain.ports.employees.name_source import EmployeeNameSource
from domain.use_cases.employee_resolution import EmployeeResolver


@pytest.mark.anyio
async def test_resolver_reuses_stored_employee_using_graph_name_order() -> None:
    directory = create_autospec(EmployeeDirectory, instance=True, spec_set=True)
    source = create_autospec(EmployeeNameSource, instance=True, spec_set=True)
    employee = Employee(
        "employee-1",
        display_name="Noor de Vries",
        given_name="Noor",
        surname="Vries de",
    )
    directory.find_employees.return_value = [employee]
    resolver = EmployeeResolver(directory, source)

    assert await resolver.resolve_employee(" NOOR  Vries de ") == employee
    assert await resolver.resolve_employee("Noor Vries de") == employee

    directory.find_employees.assert_awaited_once_with("noor vries de")
    source.find_employees.assert_not_awaited()


@pytest.mark.anyio
async def test_resolver_looks_up_missing_employee_and_caches_result() -> None:
    directory = create_autospec(EmployeeDirectory, instance=True, spec_set=True)
    source = create_autospec(EmployeeNameSource, instance=True, spec_set=True)
    employee = Employee("inactive-1", given_name="Noor", surname="Vries de")
    directory.find_employees.return_value = []
    source.find_employees.return_value = [employee]
    resolver = EmployeeResolver(directory, source)

    assert await resolver.resolve_employee("Noor Vries de") == employee
    assert await resolver.resolve_employee(" noor vries de ") == employee

    directory.find_employees.assert_awaited_once_with("noor vries de")
    source.find_employees.assert_awaited_once_with("noor vries de")


@pytest.mark.anyio
async def test_resolver_preserves_local_ambiguity_without_querying_graph() -> None:
    directory = create_autospec(EmployeeDirectory, instance=True, spec_set=True)
    source = create_autospec(EmployeeNameSource, instance=True, spec_set=True)
    directory.find_employees.return_value = [
        Employee("employee-1", given_name="Noor", surname="Vries de"),
        Employee("employee-2", given_name="Noor", surname="Vries de"),
    ]
    resolver = EmployeeResolver(directory, source)

    assert await resolver.resolve_employee("Noor Vries de") is None

    source.find_employees.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("candidate_count", [0, 2])
async def test_resolver_caches_unmatched_and_ambiguous_remote_names(
    candidate_count: int,
) -> None:
    directory = create_autospec(EmployeeDirectory, instance=True, spec_set=True)
    source = create_autospec(EmployeeNameSource, instance=True, spec_set=True)
    directory.find_employees.return_value = []
    source.find_employees.return_value = [
        Employee(f"employee-{number}", given_name="Noor", surname="Vries de")
        for number in range(candidate_count)
    ]
    resolver = EmployeeResolver(directory, source)

    assert await resolver.resolve_employee("Noor Vries de") is None
    assert await resolver.resolve_employee("NOOR Vries de") is None

    source.find_employees.assert_awaited_once_with("noor vries de")


@pytest.mark.anyio
async def test_resolver_propagates_lookup_failure_and_allows_retry() -> None:
    directory = create_autospec(EmployeeDirectory, instance=True, spec_set=True)
    source = create_autospec(EmployeeNameSource, instance=True, spec_set=True)
    directory.find_employees.return_value = []
    employee = Employee("employee-1", given_name="Noor", surname="Vries de")
    source.find_employees.side_effect = [
        ConnectionError("Graph unavailable"),
        [employee],
    ]
    resolver = EmployeeResolver(directory, source)

    with pytest.raises(EmployeeLookupUnavailable) as error:
        await resolver.resolve_employee("Noor Vries de")
    assert isinstance(error.value.__cause__, ConnectionError)
    assert await resolver.resolve_employee("Noor Vries de") == employee
    assert source.find_employees.await_count == 2
