"""Publish employee profiles and source-backed UBW FRIS facts in TypeDB."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, cast, override
from uuid import uuid4

from typedb.driver import Transaction, TransactionType

from domain.models.base import ValueObject
from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.models.person import Person, PersonId
from domain.models.ubwfris import IbRow, RhaRow
from domain.ports.employees.directory import EmployeeDirectory
from domain.ports.employees.employee_store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
)
from domain.use_cases.employee_resolution import (
    normalize_employee_name,
)
from infrastructure.typedb.base import TypeDbBase
from infrastructure.typedb.query import execute as _execute
from infrastructure.typedb.query import rows as _rows
from infrastructure.typedb.workbook_projection import WorkbookProjection


@dataclass(frozen=True)
class UbwfrisResolvedRow(ValueObject):
    row: IbRow | RhaRow
    employee: Employee | None
    manager: Employee | None = None
    employee_resolution: str = "unmatched"
    manager_resolution: str = "unmatched"
    person: Person | None = None
    manager_person: Person | None = None


def _normalize_employee(employee: Employee) -> Employee:
    details = employee.self_reported_details or EmployeeSelfReportedDetails()
    employment = employee.employment_details or EmploymentDetails()
    if not employment.company_name and not employment.department:
        employment = EmploymentDetails()
    return Employee(
        id=employee.id,
        display_name=employee.display_name,
        given_name=employee.given_name,
        surname=employee.surname,
        mail=employee.mail,
        employment_details=employment,
        self_reported_details=EmployeeSelfReportedDetails(
            sorted(set(details.skills)) if details.skills else None,
            sorted(set(details.responsibilities)) if details.responsibilities else None,
            sorted(set(details.interests)) if details.interests else None,
        ),
        account_enabled=employee.account_enabled,
    )


class KnowledgeGraphTypeDb(EmployeeDirectory):
    """Own graph publication transactions, independent from run orchestration."""

    def __init__(self, base: TypeDbBase) -> None:
        self._base: TypeDbBase = base

    def _read_values(
        self, transaction: Transaction, query: str, values: dict[str, str]
    ) -> dict[str, list[object]]:
        result: dict[str, list[object]] = {}
        for row in _rows(transaction, query, [values]):
            value = row.get("value")
            if value is not None:
                label = value.as_attribute().get_type().get_label()
                result.setdefault(label, []).append(value.try_get_value())
        return result

    def _get_person(
        self, transaction: Transaction, person_id: PersonId
    ) -> Person | None:
        values = self._read_values(
            transaction,
            """given $id: string;
            match $person isa person, has person_id == $id, has $value;
            select $value;""",
            {"id": person_id.id},
        )
        if not values:
            return None
        return Person(
            person_id,
            cast(str | None, next(iter(values.get("display_name", [])), None)),
            cast(str | None, next(iter(values.get("given_name", [])), None)),
            cast(str | None, next(iter(values.get("surname", [])), None)),
        )

    def _get_person_for_microsoft_identity(
        self, transaction: Transaction, graph_id: str
    ) -> Person | None:
        rows = _rows(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa microsoft_association,
              links (microsoft_identity: $identity, microsoft_subject: $person);
            $person has person_id $id;
            select $id;""",
            [{"graph_id": graph_id}],
        )
        row = next(rows, None)
        if row is None:
            return None
        person_id = row.get("id")
        if person_id is None:
            raise RuntimeError("Microsoft association has no person identifier")
        return self._get_person(
            transaction, PersonId(person_id.as_attribute().get_string())
        )

    async def get_person(self, person_id: PersonId) -> Person | None:
        with self._base.transaction(TransactionType.READ) as transaction:
            return self._get_person(transaction, person_id)

    async def get_person_for_microsoft_identity(self, graph_id: str) -> Person | None:
        with self._base.transaction(TransactionType.READ) as transaction:
            return self._get_person_for_microsoft_identity(transaction, graph_id)

    def _get_employee_employment(
        self, transaction: Transaction, graph_id: str
    ) -> EmploymentDetails:
        rows = _rows(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $employment isa employment, has microsoft_profile_source == $graph_id, links (employer: $unit);
            $unit has name $name;
            select $unit, $name;""",
            [{"graph_id": graph_id}],
        )
        row = next(rows, None)
        if row is None:
            return EmploymentDetails()
        unit = row.get("unit")
        name = row.get("name")
        if unit is None or name is None:
            raise RuntimeError("Employment has no employer")
        unit_name = name.as_attribute().get_string()
        company_name = unit_name
        department = None
        if unit.as_entity().get_type().get_label() == "department":
            department = unit_name
            companies = self._read_values(
                transaction,
                """given $graph_id: string;
                match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                $employment isa employment, has microsoft_profile_source == $graph_id, links (employer: $department);
                $structure isa organization_structure,
                  links (organization_parent: $organization, organization_child: $department);
                $organization has name $value;
                select $value;""",
                {"graph_id": graph_id},
            )
            company_name = cast(str | None, next(iter(companies.get("name", [])), None))
        titles = self._read_values(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $employment isa employment, has microsoft_profile_source == $graph_id, has job_title $value;
            select $value;""",
            {"graph_id": graph_id},
        )
        title = cast(str | None, next(iter(titles.get("job_title", [])), None))
        return EmploymentDetails(company_name, department, title)

    def _get_employee_topics(
        self, transaction: Transaction, graph_id: str
    ) -> EmployeeSelfReportedDetails:
        names_by_type: dict[str, list[str]] = {}
        for row in _rows(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa topic_association, has microsoft_profile_source == $graph_id, links (topic: $topic);
            $topic has name $name;
            select $association, $name;""",
            [{"graph_id": graph_id}],
        ):
            association = row.get("association")
            name = row.get("name")
            if association is not None and name is not None:
                kind = association.as_relation().get_type().get_label()
                names_by_type.setdefault(kind, []).append(
                    name.as_attribute().get_string()
                )
        return EmployeeSelfReportedDetails(
            sorted(set(names_by_type.get("competency", []))) or None,
            sorted(set(names_by_type.get("responsibility", []))) or None,
            sorted(set(names_by_type.get("interest", []))) or None,
        )

    def _get_employee(self, transaction: Transaction, graph_id: str) -> Employee | None:
        person = self._get_person_for_microsoft_identity(transaction, graph_id)
        if person is None:
            return None
        enabled = self._read_values(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id,
              has account_enabled $value;
            select $value;""",
            {"graph_id": graph_id},
        )
        contacts = self._read_values(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa contact_association, has microsoft_profile_source == $graph_id, links (contact: $card);
            $card has mail $value;
            select $value;""",
            {"graph_id": graph_id},
        )
        return Employee(
            graph_id,
            person.display_name,
            person.given_name,
            person.surname,
            cast(str | None, next(iter(contacts.get("mail", [])), None)),
            self._get_employee_employment(transaction, graph_id),
            self._get_employee_topics(transaction, graph_id),
            cast(bool | None, next(iter(enabled.get("account_enabled", [])), None)),
        )

    @override
    async def get_employee(self, employee_id: str) -> Employee | None:
        with self._base.transaction(TransactionType.READ) as transaction:
            return self._get_employee(transaction, employee_id)

    @override
    async def find_employees(self, name: str) -> list[Employee]:
        normalized_name = normalize_employee_name(name)
        with self._base.transaction(TransactionType.READ) as transaction:
            employee_ids: list[str] = []
            for row in _rows(
                transaction,
                """match
                $identity isa microsoft_identity, has microsoft_identity_id $id;
                $association isa microsoft_association,
                  links (microsoft_identity: $identity, microsoft_subject: $person);
                $person has given_name $given, has surname $surname;
                select $id, $given, $surname;""",
            ):
                graph_id = row.get("id")
                given = row.get("given")
                surname = row.get("surname")
                if graph_id is None or given is None or surname is None:
                    continue
                full_name = f"{given.as_attribute().get_string()} {surname.as_attribute().get_string()}"
                if normalize_employee_name(full_name) == normalized_name:
                    employee_ids.append(graph_id.as_attribute().get_string())
            return [
                employee
                for employee_id in employee_ids
                if (employee := self._get_employee(transaction, employee_id))
                is not None
            ]

    async def employee_write_outcome(self, employee: Employee) -> EmployeeWriteOutcome:
        current = await self.get_employee(employee.id)
        if current is None:
            return EmployeeWriteOutcome.CREATED
        return (
            EmployeeWriteOutcome.UNCHANGED
            if current == _normalize_employee(employee)
            else EmployeeWriteOutcome.UPDATED
        )

    def _clear_employee_relations(
        self, transaction: Transaction, graph_id: str
    ) -> None:
        # Source provenance keeps refresh scoped to the imported profile facts.
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            { $fact isa employment; } or { $fact isa topic_association; };
            $fact has microsoft_profile_source == $graph_id;
            delete $fact;""",
            [{"graph_id": graph_id}],
        )

    def _write_employee_contact(
        self, transaction: Transaction, employee: Employee
    ) -> None:
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa contact_association, has microsoft_profile_source == $graph_id, links (contact: $card);
            $card has mail $mail;
            delete has $mail of $card;""",
            [{"graph_id": employee.id}],
        )
        if employee.mail is not None:
            # Reuse this source's card, preserving any other contact values on it.
            _execute(
                transaction,
                """given $graph_id: string;
                match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                $association isa microsoft_association, links (microsoft_identity: $identity, microsoft_subject: $person);
                put $card isa contact_card;
                $contact isa contact_association, links (owner: $person, contact: $card),
                  has microsoft_profile_source == $graph_id;""",
                [{"graph_id": employee.id}],
            )
            _execute(
                transaction,
                """given $graph_id: string, $mail: string;
                match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                $association isa contact_association, has microsoft_profile_source == $graph_id, links (contact: $card);
                insert $card has mail == $mail;""",
                [{"graph_id": employee.id, "mail": employee.mail}],
            )
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa contact_association, has microsoft_profile_source == $graph_id, links (contact: $card);
            not { $card has contact_value $value; };
            delete $association; $card;""",
            [{"graph_id": employee.id}],
        )

    def _write_employee_employment(
        self, transaction: Transaction, employee: Employee
    ) -> None:
        employment = employee.employment_details or EmploymentDetails()
        if not employment.company_name and not employment.department:
            return
        params = {"graph_id": employee.id}
        declarations = ["$graph_id: string"]
        matches = [
            "$identity isa microsoft_identity, has microsoft_identity_id == $graph_id;",
            "$association isa microsoft_association, links (microsoft_identity: $identity, microsoft_subject: $person);",
        ]
        if employment.company_name:
            _execute(
                transaction,
                "given $company: string; put $unit isa organization, has name == $company;",
                [{"company": employment.company_name}],
            )
            params["company"] = employment.company_name
            declarations.append("$company: string")
            matches.append("$organization isa organization, has name == $company;")
        if employment.department:
            params["department"] = employment.department
            declarations.append("$department: string")
            if employment.company_name:
                _execute(
                    transaction,
                    """given $company: string, $department: string;
                    match $organization isa organization, has name == $company;
                    put $unit isa department, has name == $department;
                    (organization_parent: $organization, organization_child: $unit) isa organization_structure;""",
                    [
                        {
                            "company": employment.company_name,
                            "department": employment.department,
                        }
                    ],
                )
                matches.append("""$unit isa department, has name == $department;
                    $structure isa organization_structure, links (organization_parent: $organization, organization_child: $unit);""")
            else:
                departments = _rows(
                    transaction,
                    """given $department: string;
                    match $unit isa department, has name == $department;
                    not { $structure isa organization_structure, links (organization_child: $unit); };
                    select $unit; limit 1;""",
                    [{"department": employment.department}],
                )
                if next(departments, None) is None:
                    _execute(
                        transaction,
                        "given $department: string; insert $unit isa department, has name == $department;",
                        [{"department": employment.department}],
                    )
                matches.append("""$unit isa department, has name == $department;
                    not { $structure isa organization_structure, links (organization_child: $unit); };""")
        else:
            matches.append("$unit is $organization;")
        title = ""
        if employment.job_title is not None:
            params["title"] = employment.job_title
            declarations.append("$title: string")
            title = ", has job_title == $title"
        query = "given " + ", ".join(declarations) + "; match " + " ".join(matches)
        _execute(
            transaction,
            query
            + f""" insert
            $employment isa employment, links (employee: $person, employer: $unit){title},
              has microsoft_profile_source == $graph_id;""",
            [params],
        )

    def _write_employee_details(
        self, transaction: Transaction, employee: Employee
    ) -> None:
        details = employee.self_reported_details or EmployeeSelfReportedDetails()
        for relation_type, entries in (
            ("competency", details.skills),
            ("responsibility", details.responsibilities),
            ("interest", details.interests),
        ):
            for entry in entries or []:
                _execute(
                    transaction,
                    f"""given $graph_id: string, $topic_name: string;
                    match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                    $association isa microsoft_association, links (microsoft_identity: $identity, microsoft_subject: $person);
                    put $topic isa topic, has name == $topic_name;
                    insert $connection isa {relation_type}, links (person: $person, topic: $topic),
                      has microsoft_profile_source == $graph_id;""",
                    [{"graph_id": employee.id, "topic_name": entry}],
                )

    def _write_employee(
        self, transaction: Transaction, employee: Employee
    ) -> EmployeeWriteOutcome:
        employee = _normalize_employee(employee)
        previous = self._get_employee(transaction, employee.id)
        if previous == employee:
            return EmployeeWriteOutcome.UNCHANGED
        person = self._get_person_for_microsoft_identity(transaction, employee.id)
        if person is None:
            person = Person(
                PersonId(str(uuid4())),
                employee.display_name,
                employee.given_name,
                employee.surname,
            )
            _execute(
                transaction,
                """given $person_id: string, $graph_id: string;
                insert $person isa person, has person_id == $person_id;
                $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                (microsoft_subject: $person, microsoft_identity: $identity) isa microsoft_association;""",
                [{"person_id": person.id.id, "graph_id": employee.id}],
            )
        self._clear_employee_relations(transaction, employee.id)
        _execute(
            transaction,
            """given $person_id: string;
            match $person isa person, has person_id == $person_id, has $attribute;
            { $attribute isa display_name; } or { $attribute isa given_name; } or { $attribute isa surname; };
            delete has $attribute of $person;""",
            [{"person_id": person.id.id}],
        )
        for attribute_type, value in (
            ("display_name", employee.display_name),
            ("given_name", employee.given_name),
            ("surname", employee.surname),
        ):
            if value is not None:
                _execute(
                    transaction,
                    f"""given $person_id: string, $value: string;
                    match $person isa person, has person_id == $person_id;
                    insert $person has {attribute_type} == $value;""",
                    [{"person_id": person.id.id, "value": value}],
                )
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id, has account_enabled $enabled;
            delete has $enabled of $identity;""",
            [{"graph_id": employee.id}],
        )
        if employee.account_enabled is not None:
            _execute(
                transaction,
                """given $graph_id: string, $enabled: boolean;
                match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
                insert $identity has account_enabled == $enabled;""",
                [{"graph_id": employee.id, "enabled": employee.account_enabled}],
            )
        self._write_employee_contact(transaction, employee)
        self._write_employee_employment(transaction, employee)
        self._write_employee_details(transaction, employee)
        return (
            EmployeeWriteOutcome.CREATED
            if previous is None
            else EmployeeWriteOutcome.UPDATED
        )

    async def publish_employees(
        self, employees: Sequence[Employee]
    ) -> EmployeeSyncCounts:
        with self._base.transaction(TransactionType.WRITE) as transaction:
            counts = dict.fromkeys(EmployeeWriteOutcome, 0)
            for employee in employees:
                counts[self._write_employee(transaction, employee)] += 1
            transaction.commit()
            return EmployeeSyncCounts(
                counts[EmployeeWriteOutcome.CREATED],
                counts[EmployeeWriteOutcome.UPDATED],
                counts[EmployeeWriteOutcome.UNCHANGED],
            )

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
        return self._get_person(
            transaction, PersonId(value.as_attribute().get_string())
        )

    async def get_person_for_ubwfris_identity(
        self, employee_number: str
    ) -> Person | None:
        with self._base.transaction(TransactionType.READ) as transaction:
            return self._get_person_for_ubwfris_identity(transaction, employee_number)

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
        with self._base.transaction(TransactionType.READ) as transaction:
            return self._find_people(transaction, name)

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
    ) -> Person | None:
        person = resolved.person
        if person is None and resolved.employee is not None:
            person = self._get_person_for_microsoft_identity(
                transaction, resolved.employee.id
            )
            if person is None:
                _ = self._write_employee(transaction, resolved.employee)
                person = self._get_person_for_microsoft_identity(
                    transaction, resolved.employee.id
                )
        normalized_name = normalize_employee_name(resolved.row.employee_name)
        if person is None:
            person = people_by_name.get(normalized_name)
        if person is None and resolved.employee_resolution == "unmatched":
            candidates = self._find_people(transaction, resolved.row.employee_name)
            if len(candidates) == 1:
                person = candidates[0]
        return person

    def _write_workbook_person(
        self,
        transaction: Transaction,
        resolved: UbwfrisResolvedRow,
        people_by_name: dict[str, Person],
    ) -> Person:
        row = resolved.row
        if isinstance(row, RhaRow):
            existing = self._get_person_for_ubwfris_identity(
                transaction, row.employee_number
            )
            if existing is not None:
                return existing
        person = self._workbook_person_candidate(transaction, resolved, people_by_name)
        normalized_name = normalize_employee_name(row.employee_name)
        if (
            person is not None
            and isinstance(row, RhaRow)
            and self._has_ubwfris_identity(transaction, person)
        ):
            # A different employee number must not claim an already identified person.
            person = None
        if person is None:
            person = Person(PersonId(str(uuid4())), row.employee_name)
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
                """given $person_id: string, $employee_number: string;
                match $person isa person, has person_id == $person_id;
                insert $identity isa ubwfris_identity, has ubwfris_person_id == $employee_number;
                (ubwfris_subject: $person, ubwfris_identity: $identity) isa ubwfris_association;""",
                [{"person_id": person.id.id, "employee_number": row.employee_number}],
            )
        return person

    def _write_workbook_manager(
        self, transaction: Transaction, resolved: UbwfrisResolvedRow
    ) -> Person | None:
        if resolved.manager_person is not None:
            return resolved.manager_person
        if resolved.manager is None:
            return None
        person = self._get_person_for_microsoft_identity(
            transaction, resolved.manager.id
        )
        if person is None:
            _ = self._write_employee(transaction, resolved.manager)
            person = self._get_person_for_microsoft_identity(
                transaction, resolved.manager.id
            )
        return person

    async def publish_workbook(
        self,
        row_type: Literal["ib", "rha"],
        snapshot_id: str,
        rows: Sequence[UbwfrisResolvedRow],
    ) -> None:
        with self._base.transaction(TransactionType.WRITE) as transaction:
            projection = WorkbookProjection(transaction, row_type, snapshot_id)
            if projection.is_published():
                return
            if not rows:
                raise ValueError("A workbook must contain at least one declaration")
            people_by_name: dict[str, Person] = {}
            for resolved in rows:
                person = self._write_workbook_person(
                    transaction, resolved, people_by_name
                )
                manager = self._write_workbook_manager(transaction, resolved)
                projection.write_row(resolved.row, person, manager)
            transaction.commit()

    async def has_workbook(
        self, row_type: Literal["ib", "rha"], snapshot_id: str
    ) -> bool:
        with self._base.transaction(TransactionType.READ) as transaction:
            return WorkbookProjection(transaction, row_type, snapshot_id).is_published()

    async def delete_workbooks(
        self, row_type: Literal["ib", "rha"], snapshot_ids: Sequence[str]
    ) -> None:
        with self._base.transaction(TransactionType.WRITE) as transaction:
            WorkbookProjection.delete_snapshots(transaction, row_type, snapshot_ids)
            transaction.commit()

    def _delete_employee_profile(self, transaction: Transaction, graph_id: str) -> None:
        self._clear_employee_relations(transaction, graph_id)
        self._write_employee_contact(transaction, Employee(graph_id))
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id, has account_enabled $enabled;
            delete has $enabled of $identity;""",
            [{"graph_id": graph_id}],
        )
        references = _rows(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa microsoft_association, links (microsoft_identity: $identity, microsoft_subject: $person);
            $reference links ($person);
            not { $reference is $association; };
            select $reference; limit 1;""",
            [{"graph_id": graph_id}],
        )
        if next(references, None) is not None:
            # Keep source identity when another fact still refers to this person.
            return
        _execute(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $association isa microsoft_association, links (microsoft_identity: $identity, microsoft_subject: $person);
            delete $association; $identity; $person;""",
            [{"graph_id": graph_id}],
        )

    async def delete_employees(self) -> None:
        with self._base.transaction(TransactionType.WRITE) as transaction:
            graph_ids = [
                value.as_attribute().get_string()
                for row in _rows(
                    transaction,
                    "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;",
                )
                if (value := row.get("id")) is not None
            ]
            for graph_id in graph_ids:
                self._delete_employee_profile(transaction, graph_id)
            transaction.commit()
