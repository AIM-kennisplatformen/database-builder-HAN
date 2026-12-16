"""Read user-visible details for nodes on ranked expertise paths."""

from collections import defaultdict
from collections.abc import Iterable
from itertools import batched

from typedb.driver import Transaction

from domain.models.annotations.publication import (
    AnnotationGraphEntity,
    AnnotationGraphFact,
)
from domain.models.expertise import (
    ExpertiseNodeKind,
)
from domain.ports.expertise.search import (
    ExpertiseContactChannel,
    ExpertiseDocument,
    ExpertiseEntity,
    ExpertisePerson,
    ExpertiseProject,
    ExpertiseTopic,
)
from infrastructure.shared.typedb.query import rows

type NodeKey = tuple[ExpertiseNodeKind, str]

_ENTITY_KEYS = {
    "person": "person_id",
    "project": "project_id",
    "document": "document_id",
}
_ENTITY_FIELDS = {
    "person": ("display_name", "given_name", "surname"),
    "project": ("project_name",),
    "document": ("title",),
}


def _read_attributes(
    transaction: Transaction,
    kind: str,
    identifiers: set[str],
    visible: set[tuple[str, str, str, str]],
) -> dict[str, dict[str, str]]:
    key = _ENTITY_KEYS[kind]
    fields = _ENTITY_FIELDS[kind]
    attributes = (
        " or ".join(f"{{ $attribute isa {field}; }}" for field in fields)
        if len(fields) > 1
        else f"$attribute isa {fields[0]}"
    )
    workbook_project = (
        "try { $entity has project_id_ubwfris $workbook_key; };"
        if kind == "project"
        else ""
    )
    selected = ", $workbook_key" if workbook_project else ""
    query = f"""given $id: string;
        match $entity isa {kind}, has {key} == $id, has $attribute;
        {attributes};
        {workbook_project}
        select $id, $attribute{selected};"""
    values: dict[str, dict[str, str]] = defaultdict(dict)
    for batch in batched(sorted(identifiers), 200):
        for row in rows(transaction, query, [{"id": id_} for id_ in batch]):
            identifier, concept = row.get("id"), row.get("attribute")
            if identifier is None or concept is None:
                continue
            id_ = identifier.as_value().get_string()
            attribute = concept.as_attribute()
            field = attribute.get_type().get_label()
            raw_value = attribute.get_string()
            value = raw_value.strip()
            if not value:
                continue
            # Importers own display names and the initial names of workbook projects.
            if (
                field == "display_name"
                or (workbook_project and row.get("workbook_key") is not None)
                or (kind, id_, field, raw_value) in visible
            ):
                values[id_][field] = min(values[id_].get(field, value), value)
    return values


def _read_contact_channels(
    transaction: Transaction,
    kind: str,
    identifiers: set[str],
    visible: set[tuple[str, str, str, str]],
    visible_channels: set[tuple[str, str, str]],
    directory_channels: set[str],
) -> dict[str, tuple[ExpertiseContactChannel, ...]]:
    key = _ENTITY_KEYS[kind]
    query = f"""given $id: string;
        match $owner isa {kind}, has {key} == $id;
        $channel isa contact_channel, links (contactable: $owner, information: $card),
            has provenance_id $channel_id;
        $card isa contact_card, has provenance_id $card_id, has contact_information $value;
        select $id, $channel_id, $card_id, $value;"""
    cards: dict[tuple[str, str], dict[str, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for batch in batched(sorted(identifiers), 200):
        for row in rows(transaction, query, [{"id": id_} for id_ in batch]):
            owner, channel, card, concept = (
                row.get("id"),
                row.get("channel_id"),
                row.get("card_id"),
                row.get("value"),
            )
            if owner is None or channel is None or card is None or concept is None:
                continue
            id_ = owner.as_value().get_string()
            channel_id = channel.as_attribute().get_string()
            card_id = card.as_attribute().get_string()
            attribute = concept.as_attribute()
            field = attribute.get_type().get_label()
            raw_value = attribute.get_string()
            value = raw_value.strip()
            if not value:
                continue
            if (
                kind == "person"
                and field == "mail"
                and channel_id in directory_channels
            ) or (
                (kind, id_, card_id) in visible_channels
                and ("contact_card", card_id, field, raw_value) in visible
            ):
                cards[id_, card_id][field].add(value)

    channels: dict[str, list[ExpertiseContactChannel]] = defaultdict(list)
    for (id_, _), fields in sorted(cards.items()):
        channel = ExpertiseContactChannel(
            emails=tuple(sorted(fields.get("mail", ()))),
            phones=tuple(sorted(fields.get("phone", ()))),
            websites=tuple(sorted(fields.get("website", ()))),
        )
        if channel.emails or channel.phones or channel.websites:
            channels[id_].append(channel)
    return {id_: tuple(items) for id_, items in channels.items()}


def read_expertise_details(
    transaction: Transaction,
    nodes: Iterable[NodeKey],
    document_names: dict[str, str],
    facts: list[AnnotationGraphFact],
    directory_channels: set[str],
) -> dict[NodeKey, ExpertiseEntity]:
    visible: set[tuple[str, str, str, str]] = set()
    visible_channels: set[tuple[str, str, str]] = set()
    for fact in facts:
        target = fact.target
        if isinstance(target, AnnotationGraphEntity):
            if fact.attribute is not None and fact.value is not None:
                visible.add((target.kind, target.id, fact.attribute, fact.value))
        elif target.kind == "contact_channel" and fact.attribute is None:
            players = {role.name: role.player for role in target.roles}
            owner, card = players["contactable"], players["information"]
            visible_channels.add((owner.kind, owner.id, card.id))

    identifiers: dict[ExpertiseNodeKind, set[str]] = defaultdict(set)
    for kind, id_ in nodes:
        identifiers[kind].add(id_)

    details: dict[NodeKey, ExpertiseEntity] = {
        ("topic", id_): ExpertiseTopic(name=id_) for id_ in identifiers["topic"]
    }
    for kind in ("person", "project", "document"):
        ids = identifiers[kind]
        attributes = _read_attributes(transaction, kind, ids, visible)
        if kind == "document":
            details.update(
                {
                    (kind, id_): ExpertiseDocument(
                        file_name=document_names[id_],
                        title=attributes.get(id_, {}).get("title"),
                    )
                    for id_ in ids
                }
            )
            continue
        channels = _read_contact_channels(
            transaction, kind, ids, visible, visible_channels, directory_channels
        )
        for id_ in ids:
            fields = attributes.get(id_, {})
            contact_channels = channels.get(id_, ())
            if kind == "person":
                given_name, surname = fields.get("given_name"), fields.get("surname")
                full_name = " ".join(part for part in (given_name, surname) if part)
                details[kind, id_] = ExpertisePerson(
                    name=fields.get("display_name") or full_name or None,
                    given_name=given_name,
                    surname=surname,
                    contact_channels=contact_channels,
                )
            else:
                details[kind, id_] = ExpertiseProject(
                    name=fields.get("project_name"), contact_channels=contact_channels
                )
    return details
