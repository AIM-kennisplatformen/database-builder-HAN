"""Read published employee profiles and Microsoft identities from TypeDB."""

from typing import cast, override

import anyio
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.models.person import Person, PersonId
from domain.ports.employees.directory import EmployeeDirectory
from domain.use_cases.employee_resolution import normalize_employee_name
from infrastructure.shared.postgres.graph_provenance import load_profile_facts
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import rows as _rows


class EmployeeDirectoryTypeDb(EmployeeDirectory):
    def __init__(self, client: TypeDbClient, pool: AsyncConnectionPool) -> None:
        self._client: TypeDbClient = client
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

    def get_person_in_transaction(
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

    def get_person_for_microsoft_identity_in_transaction(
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
        return self.get_person_in_transaction(
            transaction, PersonId(person_id.as_attribute().get_string())
        )

    async def get_person(self, person_id: PersonId) -> Person | None:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self.get_person_in_transaction(transaction, person_id),
        )

    async def get_person_for_microsoft_identity(self, graph_id: str) -> Person | None:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self.get_person_for_microsoft_identity_in_transaction(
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
            $association isa topic_association, links (subject: $person, topic: $topic),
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

    def get_employee_in_transaction(
        self,
        transaction: Transaction,
        graph_id: str,
        owned_facts: dict[str, set[str]] | None = None,
    ) -> Employee | None:
        person = self.get_person_for_microsoft_identity_in_transaction(
            transaction, graph_id
        )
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
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: self.get_employee_in_transaction(
                transaction, employee_id
            ),
        )

    @override
    async def find_employees(self, name: str) -> list[Employee]:
        return await self._client.transaction(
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
            if (employee := self.get_employee_in_transaction(transaction, employee_id))
            is not None
        ]
