"""Publish UBW FRIS identities, declarations, and supporting graph facts."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from typedb.driver import Transaction, TransactionType

from domain.models.base import ValueObject
from domain.models.employee import Employee
from domain.models.person import Person, PersonId
from domain.models.ubwfris import IbRow, RhaRow
from domain.use_cases.employee_resolution import normalize_employee_name
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.shared.postgres.graph_provenance import GraphProvenanceRecord
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute as _execute
from infrastructure.shared.typedb.query import rows as _rows
from infrastructure.ubwfris.store.workbook_projection import WorkbookProjection


@dataclass(frozen=True)
class UbwfrisResolvedRow(ValueObject):
    row: IbRow | RhaRow
    employee: Employee | None
    manager: Employee | None = None
    employee_resolution: str = "unmatched"
    manager_resolution: str = "unmatched"
    person: Person | None = None
    manager_person: Person | None = None


class WorkbookGraphTypeDb:
    def __init__(
        self,
        client: TypeDbClient,
        directory: EmployeeDirectoryTypeDb,
        profiles: EmployeeProfilePublicationTypeDb,
    ) -> None:
        self._client: TypeDbClient = client
        self._directory: EmployeeDirectoryTypeDb = directory
        self._profiles: EmployeeProfilePublicationTypeDb = profiles

    def _get_person_for_ubwfris_identity(
        self, transaction: Transaction, employee_number: str
    ) -> Person | None:
        identities = _rows(
            transaction,
            """given $id: string;
            match $identity isa ubwfris_identity, has ubwfris_person_id == $id;
            $association isa ubwfris_association,
              links (ubwfris_identity: $identity, ubwfris_subject: $person);
            $person has person_id $person_id;
            select $person_id;""",
            [{"id": employee_number}],
        )
        row = next(identities, None)
        if row is None:
            return None
        value = row.get("person_id")
        if value is None:
            raise RuntimeError("UBWFRIS identity has no person")
        return self._directory.get_person_in_transaction(
            transaction, PersonId(value.as_attribute().get_string())
        )

    async def get_person_for_ubwfris_identity(
        self, employee_number: str
    ) -> Person | None:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self._get_person_for_ubwfris_identity(
                transaction, employee_number
            ),
        )

    def _find_people(self, transaction: Transaction, name: str) -> list[Person]:
        normalized_name = normalize_employee_name(name)
        values_by_id: dict[str, dict[str, str]] = {}
        for row in _rows(
            transaction,
            """match $person isa person, has person_id $id, has $name;
            $name isa name; select $id, $name;""",
        ):
            identifier = row.get("id")
            name_value = row.get("name")
            if identifier is None or name_value is None:
                continue
            person_id = identifier.as_attribute().get_string()
            attribute = name_value.as_attribute()
            values_by_id.setdefault(person_id, {})[attribute.get_type().get_label()] = (
                attribute.get_string()
            )
        people: list[Person] = []
        for person_id, values in values_by_id.items():
            person = Person(
                PersonId(person_id),
                values.get("display_name"),
                values.get("given_name"),
                values.get("surname"),
            )
            full_name = person.full_name or person.display_name
            if full_name and normalize_employee_name(full_name) == normalized_name:
                people.append(person)
        return people

    async def find_people(self, name: str) -> list[Person]:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self._find_people(transaction, name),
        )

    def _has_ubwfris_identity(self, transaction: Transaction, person: Person) -> bool:
        return (
            next(
                _rows(
                    transaction,
                    """given $id: string;
            match $person isa person, has person_id == $id;
            $association isa ubwfris_association, links (ubwfris_subject: $person);
            select $association;""",
                    [{"id": person.id.id}],
                ),
                None,
            )
            is not None
        )

    def _workbook_person_candidate(
        self,
        transaction: Transaction,
        resolved: UbwfrisResolvedRow,
        people_by_name: dict[str, Person],
        provenance: list[GraphProvenanceRecord],
    ) -> tuple[Person | None, str]:
        status = resolved.employee_resolution
        person = resolved.person
        if person is None and resolved.employee is not None:
            person = self._directory.get_person_for_microsoft_identity_in_transaction(
                transaction, resolved.employee.id
            )
            if person is None:
                _ = self._profiles.write_employee_in_transaction(
                    transaction, resolved.employee, provenance
                )
                person = (
                    self._directory.get_person_for_microsoft_identity_in_transaction(
                        transaction, resolved.employee.id
                    )
                )
        normalized_name = normalize_employee_name(resolved.row.employee_name)
        if person is None:
            person = people_by_name.get(normalized_name)
        if person is None and resolved.employee_resolution == "unmatched":
            candidates = self._find_people(transaction, resolved.row.employee_name)
            if len(candidates) == 1:
                person = candidates[0]
                status = "matched"
        return person, status

    def _write_workbook_person(
        self,
        transaction: Transaction,
        resolved: UbwfrisResolvedRow,
        people_by_name: dict[str, Person],
        provenance: list[GraphProvenanceRecord],
        snapshot_id: str,
    ) -> tuple[Person, str, bool]:
        row = resolved.row
        if isinstance(row, RhaRow):
            existing = self._get_person_for_ubwfris_identity(
                transaction, row.employee_number
            )
            if existing is not None:
                return existing, "matched", True
        person, status = self._workbook_person_candidate(
            transaction, resolved, people_by_name, provenance
        )
        normalized_name = normalize_employee_name(row.employee_name)
        if (
            person is not None
            and isinstance(row, RhaRow)
            and self._has_ubwfris_identity(transaction, person)
        ):
            # A different employee number must not claim an already identified person.
            person = None
            if status == "matched":
                status = "conflicting_employee_number"
        if person is None:
            person_id = (
                stable_graph_id("person", "ubwfris", "rha", row.employee_number)
                if isinstance(row, RhaRow)
                else stable_graph_id(
                    "person", "ubwfris", "ib", snapshot_id, row.row_number
                )
            )
            person = Person(PersonId(person_id), row.employee_name)
            _execute(
                transaction,
                """given $id: string, $name: string;
                insert $person isa person, has person_id == $id, has display_name == $name;""",
                [{"id": person.id.id, "name": row.employee_name}],
            )
        people_by_name[normalized_name] = person
        if isinstance(row, RhaRow):
            _execute(
                transaction,
                """given $person_id: string, $employee_number: string, $association_id: string;
                match $person isa person, has person_id == $person_id;
                insert $identity isa ubwfris_identity, has ubwfris_person_id == $employee_number;
                (ubwfris_subject: $person, ubwfris_identity: $identity) isa ubwfris_association, has graph_fact_id == $association_id;""",
                [
                    {
                        "person_id": person.id.id,
                        "employee_number": row.employee_number,
                        "association_id": stable_graph_id(
                            "ubwfris_association", person.id.id, row.employee_number
                        ),
                    }
                ],
            )
        return person, status, False

    def _write_workbook_manager(
        self,
        transaction: Transaction,
        resolved: UbwfrisResolvedRow,
        provenance: list[GraphProvenanceRecord],
    ) -> tuple[Person | None, str]:
        if resolved.manager_person is not None:
            return resolved.manager_person, resolved.manager_resolution
        if resolved.manager is None:
            return None, resolved.manager_resolution
        person = self._directory.get_person_for_microsoft_identity_in_transaction(
            transaction, resolved.manager.id
        )
        if person is None:
            _ = self._profiles.write_employee_in_transaction(
                transaction, resolved.manager, provenance
            )
            person = self._directory.get_person_for_microsoft_identity_in_transaction(
                transaction, resolved.manager.id
            )
        return person, resolved.manager_resolution

    async def publish_workbook(
        self,
        row_type: Literal["ib", "rha"],
        snapshot_id: str,
        rows: Sequence[UbwfrisResolvedRow],
        before_commit: Callable[
            [Mapping[int, dict[str, object]], Sequence[GraphProvenanceRecord]], None
        ]
        | None = None,
    ) -> tuple[dict[int, dict[str, object]], list[GraphProvenanceRecord]]:
        """Run the synchronous TypeDB transaction without blocking the API event loop."""
        return await self._client.transaction(
            TransactionType.WRITE,
            lambda transaction: self._publish_workbook(
                transaction, row_type, snapshot_id, rows, before_commit
            ),
        )

    def _publish_workbook(
        self,
        transaction: Transaction,
        row_type: Literal["ib", "rha"],
        snapshot_id: str,
        rows: Sequence[UbwfrisResolvedRow],
        before_commit: Callable[
            [Mapping[int, dict[str, object]], Sequence[GraphProvenanceRecord]], None
        ]
        | None,
    ) -> tuple[dict[int, dict[str, object]], list[GraphProvenanceRecord]]:
        if not rows:
            raise ValueError("A workbook must contain at least one declaration")
        projection = WorkbookProjection(transaction, row_type, snapshot_id)
        representative_id = stable_graph_id(
            f"{row_type}_hours_declaration",
            row_type,
            snapshot_id,
            rows[0].row.row_number,
        )
        if projection.is_published(representative_id):
            return {}, []
        graph_profiles: list[GraphProvenanceRecord] = []
        if row_type == "ib":
            resolutions = self._write_ib_workbook_rows(
                transaction, projection, rows, graph_profiles, snapshot_id
            )
        else:
            resolutions = self._write_rha_workbook_rows(
                transaction, projection, rows, graph_profiles, snapshot_id
            )
        for row_number, facts in projection.facts_by_row.items():
            resolutions[row_number]["facts"] = facts
        if before_commit is not None:
            before_commit(resolutions, graph_profiles)
        transaction.commit()
        return resolutions, graph_profiles

    def _write_ib_workbook_rows(
        self,
        transaction: Transaction,
        projection: WorkbookProjection,
        rows: Sequence[UbwfrisResolvedRow],
        graph_profiles: list[GraphProvenanceRecord],
        snapshot_id: str,
    ) -> dict[int, dict[str, object]]:
        people_by_name: dict[str, Person] = {}
        ib_rows: list[tuple[IbRow, Person]] = []
        resolutions: dict[int, dict[str, object]] = {}
        for resolved in rows:
            person, status, _ = self._write_workbook_person(
                transaction, resolved, people_by_name, graph_profiles, snapshot_id
            )
            ib_rows.append((cast(IbRow, resolved.row), person))
            resolutions[resolved.row.row_number] = {
                "employee": {"status": status, "person_id": person.id.id}
            }
        projection.write_ib_rows(ib_rows)
        return resolutions

    def _write_rha_workbook_rows(
        self,
        transaction: Transaction,
        projection: WorkbookProjection,
        rows: Sequence[UbwfrisResolvedRow],
        graph_profiles: list[GraphProvenanceRecord],
        snapshot_id: str,
    ) -> dict[int, dict[str, object]]:
        people_by_name: dict[str, Person] = {}
        people_by_employee_number: dict[str, tuple[Person, str, bool]] = {}
        resolutions: dict[int, dict[str, object]] = {}
        for resolved in rows:
            rha_row = cast(RhaRow, resolved.row)
            previous_resolution = people_by_employee_number.get(rha_row.employee_number)
            if previous_resolution is None:
                person, status, existing_identity = self._write_workbook_person(
                    transaction, resolved, people_by_name, graph_profiles, snapshot_id
                )
                people_by_employee_number[rha_row.employee_number] = (
                    person,
                    status,
                    existing_identity,
                )
            else:
                person, status, existing_identity = previous_resolution
                # A binding created for a fallback retains the source's uncertainty.
                if not existing_identity and resolved.employee_resolution != "matched":
                    status = resolved.employee_resolution
            manager, manager_status = self._write_workbook_manager(
                transaction, resolved, graph_profiles
            )
            projection.record_rha_person_facts(
                person, rha_row.row_number, rha_row.employee_number
            )
            manager_resolution = {"status": manager_status}
            if manager is not None:
                projection.record_rha_person_facts(manager, rha_row.row_number)
                manager_resolution["person_id"] = manager.id.id
            resolutions[rha_row.row_number] = {
                "employee": {"status": status, "person_id": person.id.id},
                "manager": manager_resolution,
            }
            projection.write_rha_row(rha_row, person, manager)
        projection.flush_rha_rows()
        return resolutions

    async def has_workbook(
        self, row_type: Literal["ib", "rha"], representative_fact_id: str
    ) -> bool:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: WorkbookProjection(
                transaction, row_type, ""
            ).is_published(representative_fact_id),
        )

    async def delete_workbook_facts(self, facts: Sequence[tuple[str, str]]) -> None:
        await self._client.transaction(
            TransactionType.WRITE,
            lambda transaction: self._delete_workbook_facts(transaction, facts),
        )

    def _delete_workbook_facts(
        self, transaction: Transaction, facts: Sequence[tuple[str, str]]
    ) -> None:
        WorkbookProjection.delete_facts(transaction, facts)
        transaction.commit()
