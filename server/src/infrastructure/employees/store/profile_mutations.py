"""Apply employee profile changes using batched TypeDB queries."""

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched

from typedb.api.concept.concept import Concept
from typedb.driver import Transaction

from domain.models.employee import Employee
from domain.models.person import Person
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute, rows

_BATCH_SIZE = 200

type Profile = tuple[Employee, Person]


def insert_employee_identities(
    transaction: Transaction, profiles: Sequence[Profile]
) -> dict[str, Concept]:
    people: dict[str, Concept] = {}
    for batch in batched(profiles, _BATCH_SIZE):
        for row in rows(
            transaction,
            """given $person: string, $id: string, $account: string,
                     $name: string?, $given: string?, $family: string?, $active: boolean?;
            insert $entity isa person, has person_id == $person, has provenance_id == $person;
            $link isa account_link_microsoft, links (microsoft_subject: $entity),
              has external_id_microsoft == $id, has provenance_id == $account;
            try { $entity has display_name == $name; };
            try { $entity has given_name == $given; };
            try { $entity has surname == $family; };
            try { $link has is_active == $active; };
            select $id, $entity;""",
            [
                {
                    "person": person.id.id,
                    "id": employee.id,
                    "account": stable_graph_id(
                        "account_link_microsoft", person.id.id, employee.id
                    ),
                    "name": employee.display_name,
                    "given": employee.given_name,
                    "family": employee.surname,
                    "active": employee.account_enabled,
                }
                for employee, person in batch
            ],
        ):
            identifier, person = row.get("id"), row.get("entity")
            if identifier is None or person is None:
                raise RuntimeError("Inserted employee has no person or identity")
            people[identifier.as_value().get_string()] = person
    if len(people) != len(profiles):
        raise RuntimeError("Employee insert did not return every Microsoft identity")
    return people


def write_employee_relations(
    transaction: Transaction,
    profiles: Sequence[Profile],
    people: dict[str, Concept],
    units_by_employee: dict[str, list[tuple[str, str, str]]],
    topics_by_employee: dict[str, list[tuple[str, str]]],
) -> None:
    units, topics = _ensure_employee_relation_targets(
        transaction, units_by_employee, topics_by_employee
    )
    employment: dict[str, list[dict[str, object]]] = {}
    assignments: dict[str, list[dict[str, object]]] = {}
    for employee, person in profiles:
        employee_units = units_by_employee[employee.id]
        if employee_units:
            unit_kind, unit, _ = employee_units[-1]
            details = employee.employment_details
            employment.setdefault(unit_kind, []).append(
                {
                    "person": people[employee.id],
                    "unit": units[unit],
                    "id": stable_graph_id("employment", person.id.id, unit),
                    "title": details.job_title if details is not None else None,
                }
            )
        for kind, name in topics_by_employee[employee.id]:
            topic = stable_graph_id("topic", name)
            assignments.setdefault(kind, []).append(
                {
                    "person": people[employee.id],
                    "topic": topics[topic],
                    "id": stable_graph_id(kind, person.id.id, topic),
                }
            )

    for kind, records in employment.items():
        for batch in batched(records, _BATCH_SIZE):
            execute(
                transaction,
                f"""given $person: person, $unit: {kind}, $id: string, $title: string?;
                put $relation isa employment, has provenance_id == $id,
                  links (employee: $person, employer: $unit);
                insert try {{ $relation has job_title == $title; }};""",
                batch,
            )
    for kind, records in assignments.items():
        for batch in batched(records, _BATCH_SIZE):
            execute(
                transaction,
                f"""given $person: person, $topic: topic, $id: string;
                put $assignment isa {kind}, has provenance_id == $id,
                  links (subject: $person, topic: $topic);""",
                batch,
            )


def _ensure_employee_relation_targets(
    transaction: Transaction,
    units_by_employee: dict[str, list[tuple[str, str, str]]],
    topics_by_employee: dict[str, list[tuple[str, str]]],
) -> tuple[dict[str, Concept], dict[str, Concept]]:
    units: dict[str, dict[str, str]] = {}
    structures: dict[str, dict[str, str]] = {}
    topics: dict[str, str] = {}
    for employee_units in units_by_employee.values():
        for kind, identifier, name in employee_units:
            units.setdefault(kind, {})[identifier] = name
        if len(employee_units) == 2:
            parent, child = employee_units[0][1], employee_units[1][1]
            identifier = stable_graph_id("organization_structure", parent, child)
            structures[identifier] = {
                "id": identifier,
                "parent": parent,
                "child": child,
            }
    for employee_topics in topics_by_employee.values():
        for _, name in employee_topics:
            topics[stable_graph_id("topic", name)] = name

    unit_concepts = {
        identifier: concept
        for kind, by_id in units.items()
        for identifier, concept in _put_named_entities(
            transaction, kind, "organization_name", by_id
        ).items()
    }
    for batch in batched(structures.values(), _BATCH_SIZE):
        execute(
            transaction,
            """given $id: string, $parent: organizational_unit, $child: department;
            put $structure isa organization_structure, has provenance_id == $id,
              links (organization_parent: $parent, organization_child: $child);""",
            [
                {
                    "id": structure["id"],
                    "parent": unit_concepts[structure["parent"]],
                    "child": unit_concepts[structure["child"]],
                }
                for structure in batch
            ],
        )
    return unit_concepts, _put_named_entities(
        transaction, "topic", "topic_name", topics
    )


def _put_named_entities(
    transaction: Transaction, kind: str, name_attribute: str, by_id: dict[str, str]
) -> dict[str, Concept]:
    concepts: dict[str, Concept] = {}
    for batch in batched(by_id.items(), _BATCH_SIZE):
        for row in rows(
            transaction,
            f"""given $id: string, $name: string;
            put $entity isa {kind}, has provenance_id == $id, has {name_attribute} == $name;
            select $id, $entity;""",
            [{"id": identifier, "name": name} for identifier, name in batch],
        ):
            identifier, concept = row.get("id"), row.get("entity")
            if identifier is None or concept is None:
                raise RuntimeError(
                    "Employee relation target has no provenance identifier"
                )
            concepts[identifier.as_value().get_string()] = concept
    return concepts


@dataclass(frozen=True)
class EmployeeProfileUpdate:
    employee: Employee
    person_concept: Concept
    account_concept: Concept
    owned_facts: dict[str, set[str]]


def update_employee_identities(
    transaction: Transaction,
    updates: Sequence[EmployeeProfileUpdate],
    protected_fact_ids: set[str],
) -> None:
    for batch in batched(updates, _BATCH_SIZE):
        parameters = [
            {"person": update.person_concept, "account": update.account_concept}
            for update in batch
        ]
        execute(
            transaction,
            """given $person: person, $account: account_link_microsoft;
            match $person has $name;
            { $name isa display_name; } or { $name isa given_name; } or { $name isa surname; };
            delete has $name of $person;""",
            parameters,
        )
        execute(
            transaction,
            """given $person: person, $account: account_link_microsoft;
            match $account has is_active $enabled;
            delete has $enabled of $account;""",
            parameters,
        )
        execute(
            transaction,
            """given $person: person, $account: account_link_microsoft,
                     $name: string?, $given: string?, $family: string?, $active: boolean?;
            insert
            try { $person has display_name == $name; };
            try { $person has given_name == $given; };
            try { $person has surname == $family; };
            try { $account has is_active == $active; };""",
            [
                parameters
                | {
                    "name": update.employee.display_name,
                    "given": update.employee.given_name,
                    "family": update.employee.surname,
                    "active": update.employee.account_enabled,
                }
                for update, parameters in zip(batch, parameters, strict=True)
            ],
        )

    for kind in ("employment", "competency", "responsibility", "interest"):
        identifiers = {
            identifier
            for update in updates
            for identifier in update.owned_facts.get(kind, set())
            if identifier not in protected_fact_ids
        }
        if not identifiers:
            continue
        removals: list[dict[str, object]] = []
        for row in rows(
            transaction,
            f"match $fact isa {kind}, has provenance_id $id; select $fact, $id;",
        ):
            identifier, fact = row.get("id"), row.get("fact")
            if identifier is None or fact is None:
                raise RuntimeError("Employee relation has no provenance identifier")
            if identifier.as_attribute().get_string() in identifiers:
                removals.append({"fact": fact})
        for batch in batched(removals, _BATCH_SIZE):
            execute(
                transaction,
                f"given $fact: {kind}; delete $fact;",
                batch,
            )


def load_employee_contact_cards(
    transaction: Transaction, identifiers: set[str]
) -> dict[str, Concept]:
    if not identifiers:
        return {}
    cards: dict[str, Concept] = {}
    for row in rows(
        transaction,
        "match $card isa contact_card, has provenance_id $id; select $card, $id;",
    ):
        identifier, card = row.get("id"), row.get("card")
        if identifier is None or card is None:
            raise RuntimeError("Contact card has no provenance identifier")
        if (key := identifier.as_attribute().get_string()) in identifiers:
            cards[key] = card
    return cards


def write_employee_contacts(
    transaction: Transaction,
    profiles: Sequence[Profile],
    people: dict[str, Concept],
    cards: dict[str, Concept],
    protected_fact_ids: set[str],
) -> set[str]:
    new_cards: list[dict[str, object]] = []
    clear_mail: list[dict[str, object]] = []
    write_mail: list[dict[str, object]] = []
    empty_candidates: dict[str, Concept] = {}
    retained_cards = set(cards)
    for employee, person in profiles:
        identifier = stable_graph_id(
            "contact_card", "microsoft_graph", employee.id, person.id.id
        )
        channel = stable_graph_id("contact_channel", person.id.id, identifier)
        card = cards.get(identifier)
        if card is None:
            if employee.mail is not None:
                new_cards.append(
                    {
                        "person": people[employee.id],
                        "id": identifier,
                        "channel": channel,
                        "mail": employee.mail,
                    }
                )
                retained_cards.add(identifier)
            continue
        if identifier not in protected_fact_ids and channel not in protected_fact_ids:
            clear_mail.append({"card": card})
        if employee.mail is None:
            empty_candidates[identifier] = card
        else:
            write_mail.append(
                {
                    "person": people[employee.id],
                    "card": card,
                    "channel": channel,
                    "mail": employee.mail,
                }
            )

    for batch in batched(new_cards, _BATCH_SIZE):
        execute(
            transaction,
            """given $person: person, $id: string, $channel: string, $mail: string;
            insert $card isa contact_card, has provenance_id == $id, has mail == $mail;
            $link isa contact_channel, has provenance_id == $channel,
              links (contactable: $person, information: $card);""",
            batch,
        )
    for batch in batched(clear_mail, _BATCH_SIZE):
        execute(
            transaction,
            """given $card: contact_card;
            match $card has mail $mail;
            delete has $mail of $card;""",
            batch,
        )
    for batch in batched(write_mail, _BATCH_SIZE):
        execute(
            transaction,
            """given $person: person, $card: contact_card, $channel: string, $mail: string;
            put $link isa contact_channel, has provenance_id == $channel,
              links (contactable: $person, information: $card);
            insert $card has mail == $mail;""",
            batch,
        )
    return retained_cards - _delete_empty_contact_cards(transaction, empty_candidates)


def _delete_empty_contact_cards(
    transaction: Transaction, candidates: dict[str, Concept]
) -> set[str]:
    deleted: set[str] = set()
    for batch in batched(candidates.items(), _BATCH_SIZE):
        for row in rows(
            transaction,
            """given $id: string, $card: contact_card;
            match not { $card has contact_information $value; };
            $association isa contact_channel, links (information: $card);
            delete $association; $card;
            select $id;""",
            [{"id": identifier, "card": card} for identifier, card in batch],
        ):
            identifier = row.get("id")
            if identifier is None:
                raise RuntimeError("Deleted contact card has no provenance identifier")
            deleted.add(identifier.as_value().get_string())
    return deleted
