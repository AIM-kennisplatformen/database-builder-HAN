"""Read employee publication snapshots without per-profile database queries."""

from dataclasses import dataclass
from typing import cast

from typedb.api.concept.concept import Concept
from typedb.driver import Transaction

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.models.person import Person, PersonId
from infrastructure.shared.typedb.query import rows


@dataclass(frozen=True)
class PublishedEmployeeProfile:
    employee: Employee
    person: Person
    person_concept: Concept
    account_concept: Concept


def load_employee_profiles(
    transaction: Transaction,
    graph_ids: set[str],
    profile_facts: dict[str, dict[str, set[str]]],
) -> dict[str, PublishedEmployeeProfile]:
    """Read the same source-owned profile fields as the employee directory."""
    if not graph_ids:
        return {}
    identities = _load_employee_identities(transaction, graph_ids)
    if not identities:
        return {}

    enabled = _load_first_attribute(
        transaction,
        """match $account isa account_link_microsoft,
          has external_id_microsoft $id, has is_active $value;
        select $id, $value;""",
        bool,
    )
    mails = _load_first_attribute(
        transaction,
        """match $card isa contact_card, has provenance_id $id, has mail $value;
        select $id, $value;""",
        str,
    )
    companies = _load_first_attribute(
        transaction,
        """match $employment isa employment, has provenance_id $id,
          links (employer: $department);
        $structure isa organization_structure,
          links (organization_parent: $organization, organization_child: $department);
        $organization has organization_name $value;
        select $id, $value;""",
        str,
    )
    titles = _load_first_attribute(
        transaction,
        """match $employment isa employment, has provenance_id $id, has job_title $value;
        select $id, $value;""",
        str,
    )
    employers = _load_employers(transaction)
    topics = _load_topics(transaction, profile_facts)

    profiles: dict[str, PublishedEmployeeProfile] = {}
    for graph_id, (person, person_concept, account_concept) in identities.items():
        owned_facts = profile_facts.get(graph_id, {})
        employment_id = next(iter(owned_facts.get("employment", set())), "")
        employer = employers.get(employment_id)
        employment = EmploymentDetails()
        if employer is not None:
            kind, name = employer
            employment = EmploymentDetails(
                companies.get(employment_id) if kind == "department" else name,
                name if kind == "department" else None,
                titles.get(employment_id),
            )
        names = topics.get(graph_id, {})
        profiles[graph_id] = PublishedEmployeeProfile(
            Employee(
                graph_id,
                person.display_name,
                person.given_name,
                person.surname,
                mails.get(next(iter(owned_facts.get("contact_card", set())), "")),
                employment,
                EmployeeSelfReportedDetails(
                    sorted(names.get("competency", set())) or None,
                    sorted(names.get("responsibility", set())) or None,
                    sorted(names.get("interest", set())) or None,
                ),
                enabled.get(graph_id),
            ),
            person,
            person_concept,
            account_concept,
        )
    return profiles


def _load_employee_identities(
    transaction: Transaction, graph_ids: set[str]
) -> dict[str, tuple[Person, Concept, Concept]]:
    identities: dict[str, tuple[PersonId, Concept, Concept]] = {}
    attributes: dict[str, dict[str, object]] = {}
    for row in rows(
        transaction,
        """match $account isa account_link_microsoft, has external_id_microsoft $graph_id,
          links (microsoft_subject: $person);
        $person has person_id $person_id, has $value;
        select $graph_id, $person_id, $value, $person, $account;""",
    ):
        graph_id, person_id, value = (
            row.get("graph_id"),
            row.get("person_id"),
            row.get("value"),
        )
        if graph_id is None or person_id is None or value is None:
            raise RuntimeError("Microsoft association has no person identifier")
        identifier = graph_id.as_attribute().get_string()
        if identifier in graph_ids:
            person_concept, account_concept = row.get("person"), row.get("account")
            if person_concept is None or account_concept is None:
                raise RuntimeError("Microsoft association has no person")
            identities[identifier] = (
                PersonId(person_id.as_attribute().get_string()),
                person_concept,
                account_concept,
            )
            attributes.setdefault(identifier, {}).setdefault(
                value.as_attribute().get_type().get_label(), value.try_get_value()
            )

    return {
        identifier: (
            Person(
                person_id,
                cast(str | None, attributes[identifier].get("display_name")),
                cast(str | None, attributes[identifier].get("given_name")),
                cast(str | None, attributes[identifier].get("surname")),
            ),
            person_concept,
            account_concept,
        )
        for identifier, (
            person_id,
            person_concept,
            account_concept,
        ) in identities.items()
    }


def _load_first_attribute[Value: (bool, str)](
    transaction: Transaction, query: str, value_type: type[Value]
) -> dict[str, Value]:
    values: dict[str, Value] = {}
    for row in rows(transaction, query):
        identifier, attribute = row.get("id"), row.get("value")
        if identifier is None or attribute is None:
            continue
        value = attribute.try_get_value()
        if not isinstance(value, value_type):
            raise TypeError("Unexpected attribute value in employee profile")
        values.setdefault(identifier.as_attribute().get_string(), value)
    return values


def _load_employers(transaction: Transaction) -> dict[str, tuple[str, str]]:
    employers: dict[str, tuple[str, str]] = {}
    for row in rows(
        transaction,
        """match $employment isa employment, has provenance_id $id,
          links (employer: $unit);
        $unit has organization_name $name;
        select $id, $unit, $name;""",
    ):
        identifier, unit, name = row.get("id"), row.get("unit"), row.get("name")
        if identifier is None or unit is None or name is None:
            raise RuntimeError("Employment has no employer")
        employers.setdefault(
            identifier.as_attribute().get_string(),
            (unit.as_entity().get_type().get_label(), name.as_attribute().get_string()),
        )

    return employers


def _load_topics(
    transaction: Transaction, profile_facts: dict[str, dict[str, set[str]]]
) -> dict[str, dict[str, set[str]]]:
    topics: dict[str, dict[str, set[str]]] = {}
    for row in rows(
        transaction,
        """match $account isa account_link_microsoft, has external_id_microsoft $graph_id,
          links (microsoft_subject: $person);
        $association isa topic_assignment, links (subject: $person, topic: $topic),
          has provenance_id $id;
        $topic has topic_name $name;
        select $graph_id, $association, $id, $name;""",
    ):
        graph_id = row.get("graph_id")
        association, identifier, name = (
            row.get("association"),
            row.get("id"),
            row.get("name"),
        )
        if (
            graph_id is None
            or association is None
            or identifier is None
            or name is None
        ):
            raise RuntimeError("Topic association has no identity")
        employee_id = graph_id.as_attribute().get_string()
        kind = association.as_relation().get_type().get_label()
        if identifier.as_attribute().get_string() in profile_facts.get(
            employee_id, {}
        ).get(kind, set()):
            topics.setdefault(employee_id, {}).setdefault(kind, set()).add(
                name.as_attribute().get_string()
            )

    return topics
