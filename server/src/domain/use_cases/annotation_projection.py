"""Translate a saved annotation into its deterministic graph contribution."""

from collections import Counter
from json import dumps
from typing import cast
from uuid import NAMESPACE_URL, uuid5

from pydantic import ValidationError

from domain.models.annotation_publication import (
    AnnotationGraphChange,
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationGraphRelation,
    AnnotationGraphRole,
    AnnotationPublicationConflict,
    GraphAttribute,
)
from domain.models.annotations import (
    AnnotationEntity,
    AnnotationMetadata,
    AnnotationPayload,
    AnnotationPerson,
    AnnotationProject,
    AnnotationReference,
    AnnotationRelation,
)


def _build_local_identifier(
    entity: AnnotationEntity, namespace: tuple[str, ...], document_id: str | None
) -> str:
    if entity.kind == "document":
        if document_id is None:
            raise AnnotationPublicationConflict(
                "Standalone annotations cannot create documents"
            )
        return document_id
    if entity.kind == "topic":
        if not entity.topic_name or not entity.topic_name.strip():
            raise AnnotationPublicationConflict("A new topic requires a topic name")
        return entity.topic_name
    if entity.kind == "project" and entity.project_id_manual:
        return entity.project_id_manual
    if (
        isinstance(entity, (AnnotationPerson, AnnotationProject))
        and entity.default_entity_id is not None
    ):
        return str(
            uuid5(
                NAMESPACE_URL,
                f"han.annotation.default:{entity.kind}:{entity.default_entity_id}",
            )
        )
    identity = dumps(
        ["han.annotation", *namespace, entity.kind, entity.id],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return str(uuid5(NAMESPACE_URL, identity))


def _build_metadata_facts(
    target: AnnotationGraphEntity | AnnotationGraphRelation,
    entries: tuple[AnnotationMetadata, ...],
) -> list[AnnotationGraphChange]:
    return [
        AnnotationGraphChange(
            fact=AnnotationGraphFact(target=target, metadata_key=key, value=value)
        )
        for key, value in sorted({(entry.key, entry.value) for entry in entries})
    ]


def _build_entity_changes(
    entity: AnnotationEntity, target: AnnotationGraphEntity
) -> list[AnnotationGraphChange]:
    fields = entity.model_dump(
        exclude={"kind", "id", "source", "metadata", "default_entity_id"}
    )
    populated = {name: value for name, value in fields.items() if value is not None}
    if entity.source == "graph" and populated:
        raise AnnotationPublicationConflict(
            f"Existing {entity.kind} fields are read-only"
        )
    changes = [
        AnnotationGraphChange(
            fact=AnnotationGraphFact(target=target), create=entity.source == "local"
        )
    ]
    for name, value in populated.items():
        if name in {"topic_name", "project_id_manual"}:
            continue
        changes.append(
            AnnotationGraphChange(
                fact=AnnotationGraphFact(
                    target=target, attribute=cast(GraphAttribute, name), value=value
                )
            )
        )
    metadata = getattr(entity, "metadata", ())
    changes.extend(_build_metadata_facts(target, metadata))
    return changes


def _validate_contact_cards(payload: AnnotationPayload) -> None:
    channel_counts = Counter(
        (relation.information.source, relation.information.id)
        for relation in payload.relations
        if relation.kind == "contact_channel"
    )
    for entity in payload.entities:
        if entity.kind != "contact_card":
            continue
        if entity.source == "local" and not any(
            value and value.strip()
            for value in (entity.mail, entity.phone, entity.website)
        ):
            raise AnnotationPublicationConflict(
                "A new contact card requires an email, phone, or website"
            )
        if channel_counts[(entity.source, entity.id)] != 1:
            raise AnnotationPublicationConflict(
                "A contact card must belong to exactly one contact channel"
            )
    if any(count != 1 for count in channel_counts.values()):
        raise AnnotationPublicationConflict(
            "A contact card must belong to exactly one contact channel"
        )


def _build_relation_changes(
    relation: AnnotationRelation, local_entities: dict[str, AnnotationGraphEntity]
) -> list[AnnotationGraphChange]:
    roles: list[AnnotationGraphRole] = []
    changes: list[AnnotationGraphChange] = []
    for name, player in relation:
        if not isinstance(player, AnnotationReference):
            continue
        target = (
            local_entities[player.id]
            if player.source == "local"
            else AnnotationGraphEntity(kind=player.kind, id=player.id)
        )
        roles.append(AnnotationGraphRole(name=name, player=target))
        changes.append(
            AnnotationGraphChange(
                fact=AnnotationGraphFact(target=target),
                create=player.source == "local",
            )
        )
    graph_relation = AnnotationGraphRelation(
        kind=relation.kind, roles=tuple(sorted(roles, key=lambda role: role.name))
    )
    changes.append(
        AnnotationGraphChange(fact=AnnotationGraphFact(target=graph_relation))
    )
    if relation.kind == "employment" and relation.job_title is not None:
        changes.append(
            AnnotationGraphChange(
                fact=AnnotationGraphFact(
                    target=graph_relation,
                    attribute="job_title",
                    value=relation.job_title,
                )
            )
        )
    changes.extend(
        _build_metadata_facts(graph_relation, getattr(relation, "metadata", ()))
    )
    return changes


def build_annotation_projection(
    payload: AnnotationPayload, drive_id: str, item_id: str
) -> tuple[AnnotationGraphChange, ...]:
    """Build source-owned facts while preserving imported entity attributes."""
    document_id = dumps([drive_id, item_id], ensure_ascii=False, separators=(",", ":"))
    return _build_projection(payload, (drive_id, item_id), document_id)


_STANDALONE_ENTITY_KINDS = frozenset({"person", "project", "topic", "contact_card"})
_STANDALONE_RELATION_KINDS = frozenset(
    {
        "contact_channel",
        "employment",
        "project_participation",
        "project_management",
        "topic_assignment",
        "competency",
        "interest",
        "responsibility",
    }
)


def validate_standalone_annotation(payload: AnnotationPayload) -> None:
    if any(entity.kind not in _STANDALONE_ENTITY_KINDS for entity in payload.entities):
        raise AnnotationPublicationConflict(
            "This entity type is unavailable in standalone annotations"
        )
    for relation in payload.relations:
        if relation.kind not in _STANDALONE_RELATION_KINDS:
            raise AnnotationPublicationConflict(
                "This relation type is unavailable in standalone annotations"
            )
        if any(
            isinstance(player, AnnotationReference) and player.kind == "document"
            for _, player in relation
        ):
            raise AnnotationPublicationConflict(
                "Standalone annotations cannot reference documents"
            )


def build_standalone_annotation_projection(
    payload: AnnotationPayload, annotation_id: str
) -> tuple[AnnotationGraphChange, ...]:
    validate_standalone_annotation(payload)
    return _build_projection(payload, ("standalone", annotation_id, "draft"), None)


def _build_projection(
    payload: AnnotationPayload, namespace: tuple[str, ...], document_id: str | None
) -> tuple[AnnotationGraphChange, ...]:
    try:
        payload = AnnotationPayload.model_validate(payload.model_dump())
    except ValidationError as exc:
        raise AnnotationPublicationConflict("The saved annotation is invalid") from exc
    local_entities = {
        entity.id: AnnotationGraphEntity(
            kind=entity.kind, id=_build_local_identifier(entity, namespace, document_id)
        )
        for entity in payload.entities
        if entity.source == "local"
    }
    if sum(entity.kind == "document" for entity in local_entities.values()) > 1:
        raise AnnotationPublicationConflict(
            "Only one new document can represent the selected SharePoint file"
        )
    _validate_contact_cards(payload)
    changes: list[AnnotationGraphChange] = []
    for entity in payload.entities:
        target = (
            local_entities[entity.id]
            if entity.source == "local"
            else AnnotationGraphEntity(kind=entity.kind, id=entity.id)
        )
        changes.extend(_build_entity_changes(entity, target))

    for relation in payload.relations:
        changes.extend(_build_relation_changes(relation, local_entities))

    distinct: dict[str, AnnotationGraphChange] = {}
    for change in changes:
        key = change.fact.model_dump_json()
        previous = distinct.get(key)
        if previous is None or change.create:
            distinct[key] = change
    return tuple(distinct.values())
