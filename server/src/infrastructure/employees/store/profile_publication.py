"""Publish employee profiles atomically and retain their source evidence."""

from collections.abc import Callable, Sequence

import anyio
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.models.person import Person, PersonId
from domain.ports.employees.store import (
    EmployeeSyncCounts,
    EmployeeWriteOutcome,
)
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_mutations import (
    EmployeeProfileUpdate,
    insert_employee_identities,
    load_employee_contact_cards,
    update_employee_identities,
    write_employee_contacts,
    write_employee_relations,
)
from infrastructure.employees.store.profile_snapshot import load_employee_profiles
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    load_profile_facts,
    load_profiles_facts,
)
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute as _execute
from infrastructure.shared.typedb.query import rows as _rows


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


def _employee_topics(employee: Employee) -> list[tuple[str, str]]:
    details = employee.self_reported_details or EmployeeSelfReportedDetails()
    return [
        (kind, entry)
        for kind, entries in (
            ("competency", details.skills),
            ("responsibility", details.responsibilities),
            ("interest", details.interests),
        )
        for entry in entries or []
    ]


class EmployeeProfilePublicationTypeDb:
    def __init__(
        self,
        client: TypeDbClient,
        pool: AsyncConnectionPool,
        directory: EmployeeDirectoryTypeDb,
    ) -> None:
        self._client: TypeDbClient = client
        self._pool: AsyncConnectionPool = pool
        self._directory: EmployeeDirectoryTypeDb = directory

    async def employee_write_outcome(
        self, employee: Employee, owned_facts: dict[str, set[str]] | None = None
    ) -> EmployeeWriteOutcome:
        current = await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self._directory.get_employee_in_transaction(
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
                    f"given $id: string; match $fact isa {kind}, has provenance_id == $id; delete $fact;",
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
        contact_id = stable_graph_id("contact_channel", person.id.id, card_id)
        protected = protected_fact_ids or set()
        if card_id not in protected and contact_id not in protected:
            _execute(
                transaction,
                """given $id: string;
            match $card isa contact_card, has provenance_id == $id, has mail $mail;
            delete has $mail of $card;""",
                [{"id": card_id}],
            )
        if employee.mail is not None:
            _execute(
                transaction,
                """given $card: string, $contact: string, $person: string, $mail: string;
                match $owner isa person, has person_id == $person;
                put $card_entity isa contact_card, has provenance_id == $card;
                put $association isa contact_channel, has provenance_id == $contact,
                  links (contactable: $owner, information: $card_entity);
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
            match $card isa contact_card, has provenance_id == $id;
            not { $card has contact_information $value; };
            $association isa contact_channel, links (information: $card);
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
                    "organizational_unit",
                    stable_graph_id("organizational_unit", employment.company_name),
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
                f"given $id: string, $name: string; put $unit isa {kind}, has provenance_id == $id, has organization_name == $name;",
                [{"id": identifier, "name": name}],
            )
        if not units:
            return
        if len(units) == 2:
            parent_id, child_id = units[0][1], units[1][1]
            _execute(
                transaction,
                """given $id: string, $parent: string, $child: string;
                match $parent_unit isa organizational_unit, has provenance_id == $parent;
                $child_unit isa department, has provenance_id == $child;
                put $structure isa organization_structure, has provenance_id == $id,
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
            $unit_entity isa organization, has provenance_id == $unit;
            put $employment isa employment, has provenance_id == $id,
              links (employee: $person_entity, employer: $unit_entity);""",
            [parameters],
        )
        if employment.job_title is not None:
            _execute(
                transaction,
                """given $id: string, $title: string;
                match $employment isa employment, has provenance_id == $id;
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
                    put $topic_entity isa topic, has provenance_id == $topic, has topic_name == $name;
                    put $association_entity isa {kind}, has provenance_id == $association,
                      links (subject: $person_entity, topic: $topic_entity);""",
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
        card_id = stable_graph_id(
            "contact_card", "microsoft_graph", employee.id, person.id.id
        )
        card = next(
            _rows(
                transaction,
                "given $id: string; match $card isa contact_card, has provenance_id == $id; select $card;",
                [{"id": card_id}],
            ),
            None,
        )
        self._record_employee_evidence(employee, person, provenance, card is not None)

    def _record_employee_evidence(
        self,
        employee: Employee,
        person: Person,
        provenance: list[GraphProvenanceRecord],
        contact_exists: bool,
    ) -> None:
        facts = [
            ("person", person.id.id),
            (
                "account_link_microsoft",
                stable_graph_id("account_link_microsoft", person.id.id, employee.id),
            ),
        ]
        if contact_exists:
            card_id = stable_graph_id(
                "contact_card", "microsoft_graph", employee.id, person.id.id
            )
            facts.extend(
                (
                    ("contact_card", card_id),
                    (
                        "contact_channel",
                        stable_graph_id("contact_channel", person.id.id, card_id),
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
        for kind, entry in _employee_topics(employee):
            topic = stable_graph_id("topic", entry)
            facts.extend(
                (("topic", topic), (kind, stable_graph_id(kind, person.id.id, topic)))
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
            match $identity isa account_link_microsoft, has external_id_microsoft == $id, has is_active $enabled;
            delete has $enabled of $identity;""",
            [{"id": employee.id}],
        )
        if employee.account_enabled is not None:
            _execute(
                transaction,
                """given $id: string, $enabled: boolean;
                match $identity isa account_link_microsoft, has external_id_microsoft == $id;
                insert $identity has is_active == $enabled;""",
                [{"id": employee.id, "enabled": employee.account_enabled}],
            )

    def write_employee_in_transaction(
        self,
        transaction: Transaction,
        employee: Employee,
        provenance: list[GraphProvenanceRecord] | None = None,
        protected_fact_ids: set[str] | None = None,
        owned_facts: dict[str, set[str]] | None = None,
    ) -> EmployeeWriteOutcome:
        employee = _normalize_employee(employee)
        person = self._directory.get_person_for_microsoft_identity_in_transaction(
            transaction, employee.id
        )
        if owned_facts is None:
            owned_facts = (
                anyio.from_thread.run(load_profile_facts, self._pool, employee.id)
                if person is not None
                else {}
            )
        previous = self._directory.get_employee_in_transaction(
            transaction, employee.id, owned_facts
        )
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
                insert $person_entity isa person, has person_id == $person, has provenance_id == $person;
                $account isa account_link_microsoft, has external_id_microsoft == $identity,
                  has provenance_id == $association, links (microsoft_subject: $person_entity);""",
                [
                    {
                        "person": person.id.id,
                        "identity": employee.id,
                        "association": stable_graph_id(
                            "account_link_microsoft", person.id.id, employee.id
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
        return await self._client.transaction(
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
        result = self._write_profiles(
            transaction,
            employees,
            provenance,
            protected_fact_ids or set(),
            profile_facts,
        )
        if before_commit is not None:
            before_commit(result)
        transaction.commit()
        return result

    def _write_profiles(
        self,
        transaction: Transaction,
        employees: Sequence[Employee],
        provenance: list[GraphProvenanceRecord] | None,
        protected_fact_ids: set[str],
        profile_facts: dict[str, dict[str, set[str]]],
    ) -> EmployeeSyncCounts:
        identifiers = {employee.id for employee in employees}
        existing = load_employee_profiles(transaction, identifiers, profile_facts)
        # Multiple Microsoft accounts can point to one person. Preserve the
        # input order when their updates can affect the same graph facts.
        if len(identifiers) != len(employees) or len(
            {profile.person.id for profile in existing.values()}
        ) != len(existing):
            return self._write_profiles_in_order(
                transaction, employees, provenance, protected_fact_ids, profile_facts
            )

        profiles: list[tuple[Employee, Person]] = []
        new_profiles: list[tuple[Employee, Person]] = []
        changes: list[tuple[Employee, Person]] = []
        updates: list[EmployeeProfileUpdate] = []
        people = {}
        for record in employees:
            employee = _normalize_employee(record)
            current = existing.get(employee.id)
            if current is None:
                person = Person(
                    PersonId(stable_graph_id("person", "microsoft_graph", employee.id)),
                    employee.display_name,
                    employee.given_name,
                    employee.surname,
                )
                new_profiles.append((employee, person))
                changes.append((employee, person))
            else:
                person = current.person
                people[employee.id] = current.person_concept
                if current.employee != employee:
                    changes.append((employee, person))
                    updates.append(
                        EmployeeProfileUpdate(
                            employee,
                            current.person_concept,
                            current.account_concept,
                            profile_facts.get(employee.id, {}),
                        )
                    )
            profiles.append((employee, person))

        people.update(insert_employee_identities(transaction, new_profiles))
        update_employee_identities(transaction, updates, protected_fact_ids)
        cards = load_employee_contact_cards(
            transaction,
            {
                stable_graph_id(
                    "contact_card", "microsoft_graph", employee.id, person.id.id
                )
                for employee, person in (
                    profiles if provenance is not None else changes
                )
            },
        )
        retained_cards = write_employee_contacts(
            transaction, changes, people, cards, protected_fact_ids
        )
        write_employee_relations(
            transaction,
            changes,
            people,
            {employee.id: self._employee_units(employee) for employee, _ in changes},
            {employee.id: _employee_topics(employee) for employee, _ in changes},
        )
        if provenance is not None:
            for employee, person in profiles:
                card_id = stable_graph_id(
                    "contact_card", "microsoft_graph", employee.id, person.id.id
                )
                self._record_employee_evidence(
                    employee, person, provenance, card_id in retained_cards
                )
        return EmployeeSyncCounts(
            len(new_profiles), len(updates), len(employees) - len(changes)
        )

    def _write_profiles_in_order(
        self,
        transaction: Transaction,
        employees: Sequence[Employee],
        provenance: list[GraphProvenanceRecord] | None,
        protected_fact_ids: set[str],
        profile_facts: dict[str, dict[str, set[str]]],
    ) -> EmployeeSyncCounts:
        counts = dict.fromkeys(EmployeeWriteOutcome, 0)
        for employee in employees:
            counts[
                self.write_employee_in_transaction(
                    transaction,
                    employee,
                    provenance,
                    protected_fact_ids,
                    profile_facts.get(employee.id, {}),
                )
            ] += 1
        return EmployeeSyncCounts(
            counts[EmployeeWriteOutcome.CREATED],
            counts[EmployeeWriteOutcome.UPDATED],
            counts[EmployeeWriteOutcome.UNCHANGED],
        )

    def _delete_employee_profile(
        self,
        transaction: Transaction,
        graph_id: str,
        protected_fact_ids: set[str],
        owned_facts: dict[str, set[str]],
    ) -> None:
        person = self._directory.get_person_for_microsoft_identity_in_transaction(
            transaction, graph_id
        )
        if person is None:
            return
        self._clear_employee_relations(transaction, owned_facts, protected_fact_ids)
        card_id = stable_graph_id(
            "contact_card", "microsoft_graph", graph_id, person.id.id
        )
        contact_id = stable_graph_id("contact_channel", person.id.id, card_id)
        if card_id not in protected_fact_ids and contact_id not in protected_fact_ids:
            self._write_employee_contact(transaction, Employee(graph_id), person)
        _execute(
            transaction,
            """given $id: string;
            match $identity isa account_link_microsoft, has external_id_microsoft == $id,
              has is_active $enabled;
            delete has $enabled of $identity;""",
            [{"id": graph_id}],
        )
        association_id = stable_graph_id(
            "account_link_microsoft", person.id.id, graph_id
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
            not { $reference has provenance_id == $association; };
            select $reference; limit 1;""",
            [{"person": person.id.id, "association": association_id}],
        )
        if next(references, None) is not None:
            return
        _execute(
            transaction,
            """given $person: string, $identity: string, $association: string;
            match $person_entity isa person, has person_id == $person;
            $account isa account_link_microsoft, has external_id_microsoft == $identity,
              has provenance_id == $association, links (microsoft_subject: $person_entity);
            delete $account; $person_entity;""",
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
        await self._client.transaction(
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
                "match $identity isa account_link_microsoft, has external_id_microsoft $id; select $id;",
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
