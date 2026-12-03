"""Publish employee profiles and source-backed UBW FRIS facts in TypeDB."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast, override

import anyio
from psycopg_pool import AsyncConnectionPool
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
from infrastructure.postgres.graph_provenance import (
    GraphProvenanceRecord,
    load_profile_facts,
    load_profiles_facts,
)
from infrastructure.typedb.base import TypeDbBase
from infrastructure.typedb.graph_ids import stable_graph_id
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

    def __init__(self, base: TypeDbBase, pool: AsyncConnectionPool) -> None:
        self._base: TypeDbBase = base
        self._pool: AsyncConnectionPool = pool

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
        return await self._base.transaction(
            TransactionType.READ,
            lambda transaction: self._get_person(transaction, person_id),
        )

    async def get_person_for_microsoft_identity(self, graph_id: str) -> Person | None:
        return await self._base.transaction(
            TransactionType.READ,
            lambda transaction: self._get_person_for_microsoft_identity(
                transaction, graph_id
            ),
        )

    def _get_employee_employment(
        self, transaction: Transaction, owned_facts: dict[str, set[str]]
    ) -> EmploymentDetails:
        fact_id = next(iter(owned_facts.get("employment", set())), None)
        if fact_id is None:
            return EmploymentDetails()
        employers = _rows(
            transaction,
            """given $id: string;
            match $employment isa employment, has graph_fact_id == $id,
              links (employer: $unit);
            $unit has name $name;
            select $unit, $name;""",
            [{"id": fact_id}],
        )
        row = next(employers, None)
        if row is None:
            return EmploymentDetails()
        unit, name = row.get("unit"), row.get("name")
        if unit is None or name is None:
            raise RuntimeError("Employment has no employer")
        company_name = name.as_attribute().get_string()
        department = None
        if unit.as_entity().get_type().get_label() == "department":
            department = company_name
            companies = self._read_values(
                transaction,
                """given $id: string;
                match $employment isa employment, has graph_fact_id == $id,
                  links (employer: $department);
                $structure isa organization_structure,
                  links (organization_parent: $organization, organization_child: $department);
                $organization has name $value; select $value;""",
                {"id": fact_id},
            )
            company_name = cast(str | None, next(iter(companies.get("name", [])), None))
        titles = self._read_values(
            transaction,
            """given $id: string;
            match $employment isa employment, has graph_fact_id == $id,
              has job_title $value; select $value;""",
            {"id": fact_id},
        )
        title = cast(str | None, next(iter(titles.get("job_title", [])), None))
        return EmploymentDetails(company_name, department, title)

    def _get_employee_topics(
        self, transaction: Transaction, graph_id: str, owned_facts: dict[str, set[str]]
    ) -> EmployeeSelfReportedDetails:
        names_by_type: dict[str, list[str]] = {}
        for row in _rows(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id;
            $identity_association isa microsoft_association,
              links (microsoft_identity: $identity, microsoft_subject: $person);
            $association isa topic_association, links (person: $person, topic: $topic),
              has graph_fact_id $id;
            $topic has name $name; select $association, $id, $name;""",
            [{"graph_id": graph_id}],
        ):
            association, identifier, name = (
                row.get("association"),
                row.get("id"),
                row.get("name"),
            )
            if association is None or identifier is None or name is None:
                raise RuntimeError("Topic association has no identity")
            kind = association.as_relation().get_type().get_label()
            topic_name = name.as_attribute().get_string()
            if identifier.as_attribute().get_string() in owned_facts.get(kind, set()):
                names_by_type.setdefault(kind, []).append(topic_name)
        return EmployeeSelfReportedDetails(
            sorted(set(names_by_type.get("competency", []))) or None,
            sorted(set(names_by_type.get("responsibility", []))) or None,
            sorted(set(names_by_type.get("interest", []))) or None,
        )

    def _get_employee(
        self,
        transaction: Transaction,
        graph_id: str,
        owned_facts: dict[str, set[str]] | None = None,
    ) -> Employee | None:
        person = self._get_person_for_microsoft_identity(transaction, graph_id)
        if person is None:
            return None
        if owned_facts is None:
            owned_facts = anyio.from_thread.run(
                load_profile_facts, self._pool, graph_id
            )
        enabled = self._read_values(
            transaction,
            """given $graph_id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $graph_id,
              has account_enabled $value; select $value;""",
            {"graph_id": graph_id},
        )
        card_id = next(iter(owned_facts.get("contact_card", set())), "")
        contacts = self._read_values(
            transaction,
            """given $id: string;
            match $card isa contact_card, has graph_fact_id == $id, has mail $value;
            select $value;""",
            {"id": card_id},
        )
        return Employee(
            graph_id,
            person.display_name,
            person.given_name,
            person.surname,
            cast(str | None, next(iter(contacts.get("mail", [])), None)),
            self._get_employee_employment(transaction, owned_facts),
            self._get_employee_topics(transaction, graph_id, owned_facts),
            cast(bool | None, next(iter(enabled.get("account_enabled", [])), None)),
        )

    @override
    async def get_employee(self, employee_id: str) -> Employee | None:
        return await self._base.transaction(
            TransactionType.READ,
            lambda transaction: self._get_employee(transaction, employee_id),
        )

    @override
    async def find_employees(self, name: str) -> list[Employee]:
        return await self._base.transaction(
            TransactionType.READ,
            lambda transaction: self._find_employees(transaction, name),
        )

    def _find_employees(self, transaction: Transaction, name: str) -> list[Employee]:
        normalized_name = normalize_employee_name(name)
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
            if (employee := self._get_employee(transaction, employee_id)) is not None
        ]

    async def employee_write_outcome(
        self, employee: Employee, owned_facts: dict[str, set[str]] | None = None
    ) -> EmployeeWriteOutcome:
        current = await self._base.transaction(
            TransactionType.READ,
            lambda transaction: self._get_employee(
                transaction, employee.id, owned_facts
            ),
        )
        if current is None:
            return EmployeeWriteOutcome.CREATED
        return (
            EmployeeWriteOutcome.UNCHANGED
            if current == _normalize_employee(employee)
            else EmployeeWriteOutcome.UPDATED
        )

    def _clear_employee_relations(
        self,
        transaction: Transaction,
        owned_facts: dict[str, set[str]],
        protected_fact_ids: set[str] | None = None,
    ) -> None:
        protected = protected_fact_ids or set()
        facts = [
            (kind, fact_id)
            for kind in ("employment", "competency", "responsibility", "interest")
            for fact_id in owned_facts.get(kind, set())
        ]
        for kind, fact_id in facts:
            if fact_id not in protected:
                _execute(
                    transaction,
                    f"given $id: string; match $fact isa {kind}, has graph_fact_id == $id; delete $fact;",
                    [{"id": fact_id}],
                )

    def _write_employee_contact(
        self,
        transaction: Transaction,
        employee: Employee,
        person: Person,
        protected_fact_ids: set[str] | None = None,
    ) -> None:
        card_id = stable_graph_id(
            "contact_card", "microsoft_graph", employee.id, person.id.id
        )
        contact_id = stable_graph_id("contact_association", person.id.id, card_id)
        protected = protected_fact_ids or set()
        if card_id not in protected and contact_id not in protected:
            _execute(
                transaction,
                """given $id: string;
            match $card isa contact_card, has graph_fact_id == $id, has mail $mail;
            delete has $mail of $card;""",
                [{"id": card_id}],
            )
        if employee.mail is not None:
            _execute(
                transaction,
                """given $card: string, $contact: string, $person: string, $mail: string;
                match $owner isa person, has person_id == $person;
                put $card_entity isa contact_card, has graph_fact_id == $card;
                put $association isa contact_association, has graph_fact_id == $contact,
                  links (owner: $owner, contact: $card_entity);
                insert $card_entity has mail == $mail;""",
                [
                    {
                        "card": card_id,
                        "contact": contact_id,
                        "person": person.id.id,
                        "mail": employee.mail,
                    }
                ],
            )
        _execute(
            transaction,
            """given $id: string;
            match $card isa contact_card, has graph_fact_id == $id;
            not { $card has contact_value $value; };
            $association isa contact_association, links (contact: $card);
            delete $association; $card;""",
            [{"id": card_id}],
        )

    @staticmethod
    def _employee_units(employee: Employee) -> list[tuple[str, str, str]]:
        employment = employee.employment_details or EmploymentDetails()
        units: list[tuple[str, str, str]] = []
        if employment.company_name:
            units.append(
                (
                    "organization",
                    stable_graph_id("organization", employment.company_name),
                    employment.company_name,
                )
            )
        if employment.department:
            units.append(
                (
                    "department",
                    stable_graph_id(
                        "department",
                        employment.company_name or "",
                        employment.department,
                    ),
                    employment.department,
                )
            )
        return units

    def _write_employee_employment(
        self, transaction: Transaction, employee: Employee, person: Person
    ) -> None:
        units = self._employee_units(employee)
        for kind, identifier, name in units:
            _execute(
                transaction,
                f"given $id: string, $name: string; put $unit isa {kind}, has graph_fact_id == $id, has name == $name;",
                [{"id": identifier, "name": name}],
            )
        if not units:
            return
        if len(units) == 2:
            parent_id, child_id = units[0][1], units[1][1]
            _execute(
                transaction,
                """given $id: string, $parent: string, $child: string;
                match $parent_unit isa organization, has graph_fact_id == $parent;
                $child_unit isa department, has graph_fact_id == $child;
                put $structure isa organization_structure, has graph_fact_id == $id,
                  links (organization_parent: $parent_unit, organization_child: $child_unit);""",
                [
                    {
                        "id": stable_graph_id(
                            "organization_structure", parent_id, child_id
                        ),
                        "parent": parent_id,
                        "child": child_id,
                    }
                ],
            )
        employment = employee.employment_details or EmploymentDetails()
        parameters: dict[str, object] = {
            "id": stable_graph_id("employment", person.id.id, units[-1][1]),
            "person": person.id.id,
            "unit": units[-1][1],
        }
        _execute(
            transaction,
            """given $id: string, $person: string, $unit: string;
            match $person_entity isa person, has person_id == $person;
            $unit_entity isa organizational_unit, has graph_fact_id == $unit;
            put $employment isa employment, has graph_fact_id == $id,
              links (employee: $person_entity, employer: $unit_entity);""",
            [parameters],
        )
        if employment.job_title is not None:
            _execute(
                transaction,
                """given $id: string, $title: string;
                match $employment isa employment, has graph_fact_id == $id;
                insert $employment has job_title == $title;""",
                [{"id": parameters["id"], "title": employment.job_title}],
            )

    def _write_employee_details(
        self, transaction: Transaction, employee: Employee, person: Person
    ) -> None:
        details = employee.self_reported_details or EmployeeSelfReportedDetails()
        for kind, entries in (
            ("competency", details.skills),
            ("responsibility", details.responsibilities),
            ("interest", details.interests),
        ):
            for entry in entries or []:
                _execute(
                    transaction,
                    f"""given $person: string, $topic: string, $name: string, $association: string;
                    match $person_entity isa person, has person_id == $person;
                    put $topic_entity isa topic, has graph_fact_id == $topic, has name == $name;
                    put $association_entity isa {kind}, has graph_fact_id == $association,
                      links (person: $person_entity, topic: $topic_entity);""",
                    [
                        {
                            "person": person.id.id,
                            "topic": stable_graph_id("topic", entry),
                            "name": entry,
                            "association": stable_graph_id(
                                kind, person.id.id, stable_graph_id("topic", entry)
                            ),
                        }
                    ],
                )

    def _collect_employee_evidence(
        self,
        transaction: Transaction,
        employee: Employee,
        person: Person,
        provenance: list[GraphProvenanceRecord],
    ) -> None:
        facts = [
            ("person", person.id.id),
            ("microsoft_identity", employee.id),
            (
                "microsoft_association",
                stable_graph_id("microsoft_association", person.id.id, employee.id),
            ),
        ]
        card_id = stable_graph_id(
            "contact_card", "microsoft_graph", employee.id, person.id.id
        )
        card = next(
            _rows(
                transaction,
                "given $id: string; match $card isa contact_card, has graph_fact_id == $id; select $card;",
                [{"id": card_id}],
            ),
            None,
        )
        if card is not None:
            facts.extend(
                (
                    ("contact_card", card_id),
                    (
                        "contact_association",
                        stable_graph_id("contact_association", person.id.id, card_id),
                    ),
                )
            )
        units = self._employee_units(employee)
        facts.extend((kind, identifier) for kind, identifier, _ in units)
        if units:
            facts.append(
                (
                    "employment",
                    stable_graph_id("employment", person.id.id, units[-1][1]),
                )
            )
        if len(units) == 2:
            facts.append(
                (
                    "organization_structure",
                    stable_graph_id("organization_structure", units[0][1], units[1][1]),
                )
            )
        details = employee.self_reported_details or EmployeeSelfReportedDetails()
        for kind, entries in (
            ("competency", details.skills),
            ("responsibility", details.responsibilities),
            ("interest", details.interests),
        ):
            for entry in entries or []:
                facts.extend(
                    (
                        ("topic", stable_graph_id("topic", entry)),
                        (
                            kind,
                            stable_graph_id(
                                kind, person.id.id, stable_graph_id("topic", entry)
                            ),
                        ),
                    )
                )
        provenance.extend(
            GraphProvenanceRecord("microsoft_graph", employee.id, 0, kind, fact_id)
            for kind, fact_id in facts
        )

    def _write_employee_attributes(
        self, transaction: Transaction, employee: Employee, person: Person
    ) -> None:
        _execute(
            transaction,
            """given $id: string;
            match $person isa person, has person_id == $id, has $attribute;
            { $attribute isa display_name; } or { $attribute isa given_name; } or { $attribute isa surname; };
            delete has $attribute of $person;""",
            [{"id": person.id.id}],
        )
        for kind, value in (
            ("display_name", employee.display_name),
            ("given_name", employee.given_name),
            ("surname", employee.surname),
        ):
            if value is not None:
                _execute(
                    transaction,
                    f"given $id: string, $value: string; match $person isa person, has person_id == $id; insert $person has {kind} == $value;",
                    [{"id": person.id.id, "value": value}],
                )
        _execute(
            transaction,
            """given $id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $id, has account_enabled $enabled;
            delete has $enabled of $identity;""",
            [{"id": employee.id}],
        )
        if employee.account_enabled is not None:
            _execute(
                transaction,
                """given $id: string, $enabled: boolean;
                match $identity isa microsoft_identity, has microsoft_identity_id == $id;
                insert $identity has account_enabled == $enabled;""",
                [{"id": employee.id, "enabled": employee.account_enabled}],
            )

    def _write_employee(
        self,
        transaction: Transaction,
        employee: Employee,
        provenance: list[GraphProvenanceRecord] | None = None,
        protected_fact_ids: set[str] | None = None,
        owned_facts: dict[str, set[str]] | None = None,
    ) -> EmployeeWriteOutcome:
        employee = _normalize_employee(employee)
        person = self._get_person_for_microsoft_identity(transaction, employee.id)
        if owned_facts is None:
            owned_facts = (
                anyio.from_thread.run(load_profile_facts, self._pool, employee.id)
                if person is not None
                else {}
            )
        previous = self._get_employee(transaction, employee.id, owned_facts)
        if person is None:
            person = Person(
                PersonId(stable_graph_id("person", "microsoft_graph", employee.id)),
                employee.display_name,
                employee.given_name,
                employee.surname,
            )
            _execute(
                transaction,
                """given $person: string, $identity: string, $association: string;
                insert $person_entity isa person, has person_id == $person;
                $identity_entity isa microsoft_identity, has microsoft_identity_id == $identity;
                $association_entity isa microsoft_association, has graph_fact_id == $association,
                  links (microsoft_subject: $person_entity, microsoft_identity: $identity_entity);""",
                [
                    {
                        "person": person.id.id,
                        "identity": employee.id,
                        "association": stable_graph_id(
                            "microsoft_association", person.id.id, employee.id
                        ),
                    }
                ],
            )
        if previous != employee:
            self._clear_employee_relations(transaction, owned_facts, protected_fact_ids)
            self._write_employee_attributes(transaction, employee, person)
            self._write_employee_contact(
                transaction, employee, person, protected_fact_ids
            )
            self._write_employee_employment(transaction, employee, person)
            self._write_employee_details(transaction, employee, person)
        if provenance is not None:
            self._collect_employee_evidence(transaction, employee, person, provenance)
        if previous == employee:
            return EmployeeWriteOutcome.UNCHANGED
        return (
            EmployeeWriteOutcome.CREATED
            if previous is None
            else EmployeeWriteOutcome.UPDATED
        )

    async def publish_employees(
        self,
        employees: Sequence[Employee],
        provenance: list[GraphProvenanceRecord] | None = None,
        before_commit: Callable[[EmployeeSyncCounts], None] | None = None,
        protected_fact_ids: set[str] | None = None,
    ) -> EmployeeSyncCounts:
        """Run the synchronous TypeDB transaction without blocking the API event loop."""
        profile_facts = await load_profiles_facts(
            self._pool, [employee.id for employee in employees]
        )
        return await self._base.transaction(
            TransactionType.WRITE,
            lambda transaction: self._publish_employees(
                transaction,
                employees,
                provenance,
                before_commit,
                protected_fact_ids,
                profile_facts,
            ),
        )

    def _publish_employees(
        self,
        transaction: Transaction,
        employees: Sequence[Employee],
        provenance: list[GraphProvenanceRecord] | None,
        before_commit: Callable[[EmployeeSyncCounts], None] | None,
        protected_fact_ids: set[str] | None,
        profile_facts: dict[str, dict[str, set[str]]],
    ) -> EmployeeSyncCounts:
        counts = dict.fromkeys(EmployeeWriteOutcome, 0)
        for employee in employees:
            counts[
                self._write_employee(
                    transaction,
                    employee,
                    provenance,
                    protected_fact_ids,
                    profile_facts.get(employee.id, {}),
                )
            ] += 1
        result = EmployeeSyncCounts(
            counts[EmployeeWriteOutcome.CREATED],
            counts[EmployeeWriteOutcome.UPDATED],
            counts[EmployeeWriteOutcome.UNCHANGED],
        )
        if before_commit is not None:
            before_commit(result)
        transaction.commit()
        return result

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
        return await self._base.transaction(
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
        return await self._base.transaction(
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
            person = self._get_person_for_microsoft_identity(
                transaction, resolved.employee.id
            )
            if person is None:
                _ = self._write_employee(transaction, resolved.employee, provenance)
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
        person = self._get_person_for_microsoft_identity(
            transaction, resolved.manager.id
        )
        if person is None:
            _ = self._write_employee(transaction, resolved.manager, provenance)
            person = self._get_person_for_microsoft_identity(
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
        return await self._base.transaction(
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
        return await self._base.transaction(
            TransactionType.READ,
            lambda transaction: WorkbookProjection(
                transaction, row_type, ""
            ).is_published(representative_fact_id),
        )

    async def delete_workbook_facts(self, facts: Sequence[tuple[str, str]]) -> None:
        await self._base.transaction(
            TransactionType.WRITE,
            lambda transaction: self._delete_workbook_facts(transaction, facts),
        )

    def _delete_workbook_facts(
        self, transaction: Transaction, facts: Sequence[tuple[str, str]]
    ) -> None:
        WorkbookProjection.delete_facts(transaction, facts)
        transaction.commit()

    def _delete_employee_profile(
        self,
        transaction: Transaction,
        graph_id: str,
        protected_fact_ids: set[str],
        owned_facts: dict[str, set[str]],
    ) -> None:
        person = self._get_person_for_microsoft_identity(transaction, graph_id)
        if person is None:
            return
        self._clear_employee_relations(transaction, owned_facts, protected_fact_ids)
        card_id = stable_graph_id(
            "contact_card", "microsoft_graph", graph_id, person.id.id
        )
        contact_id = stable_graph_id("contact_association", person.id.id, card_id)
        if card_id not in protected_fact_ids and contact_id not in protected_fact_ids:
            self._write_employee_contact(transaction, Employee(graph_id), person)
        _execute(
            transaction,
            """given $id: string;
            match $identity isa microsoft_identity, has microsoft_identity_id == $id,
              has account_enabled $enabled;
            delete has $enabled of $identity;""",
            [{"id": graph_id}],
        )
        association_id = stable_graph_id(
            "microsoft_association", person.id.id, graph_id
        )
        if any(
            identifier in protected_fact_ids
            for identifier in (person.id.id, graph_id, association_id)
        ):
            return
        references = _rows(
            transaction,
            """given $person: string, $association: string;
            match $person_entity isa person, has person_id == $person;
            $reference links ($person_entity);
            not { $reference has graph_fact_id == $association; };
            select $reference; limit 1;""",
            [{"person": person.id.id, "association": association_id}],
        )
        if next(references, None) is not None:
            return
        _execute(
            transaction,
            """given $person: string, $identity: string, $association: string;
            match $person_entity isa person, has person_id == $person;
            $identity_entity isa microsoft_identity, has microsoft_identity_id == $identity;
            $association_entity isa microsoft_association, has graph_fact_id == $association;
            delete $association_entity; $identity_entity; $person_entity;""",
            [
                {
                    "person": person.id.id,
                    "identity": graph_id,
                    "association": association_id,
                }
            ],
        )

    async def delete_employees(
        self, protected_fact_ids: set[str] | None = None
    ) -> None:
        profile_facts = await load_profiles_facts(self._pool)
        await self._base.transaction(
            TransactionType.WRITE,
            lambda transaction: self._delete_employees(
                transaction, protected_fact_ids or set(), profile_facts
            ),
        )

    def _delete_employees(
        self,
        transaction: Transaction,
        protected_fact_ids: set[str],
        profile_facts: dict[str, dict[str, set[str]]],
    ) -> None:
        graph_ids = [
            value.as_attribute().get_string()
            for row in _rows(
                transaction,
                "match $identity isa microsoft_identity, has microsoft_identity_id $id; select $id;",
            )
            if (value := row.get("id")) is not None
        ]
        for graph_id in graph_ids:
            self._delete_employee_profile(
                transaction,
                graph_id,
                protected_fact_ids,
                profile_facts.get(graph_id, {}),
            )
        transaction.commit()
