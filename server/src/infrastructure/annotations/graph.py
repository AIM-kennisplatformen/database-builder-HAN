"""Apply annotation-owned graph facts inside a coordinator-owned transaction."""

import json
from collections.abc import Sequence
from datetime import datetime

from typedb.driver import Transaction

from domain.models.annotations.publication import (
    AnnotationGraphChange,
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationGraphRelation,
    AnnotationPublicationConflict,
    AnnotationPublicationFile,
)
from infrastructure.annotations.editor import (
    ensure_annotation_editor,
    to_annotation_timestamp,
)
from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute, rows
from serialization.annotations import annotation_graph_relation_adapter

_ENTITY_KEYS = {
    "person": "person_id",
    "project": "project_id",
    "document": "document_id",
    "topic": "topic_name",
    "organization": "provenance_id",
    "contact_card": "provenance_id",
}
_RELATION_ROLES = {
    "contact_channel": {"information", "contactable"},
    "employment": {"employee", "employer"},
    "project_structure": {"parent", "child"},
    "project_material": {"project", "document"},
    "document_contribution": {"document", "person"},
    "authoring": {"document", "person"},
    "project_participation": {"project", "person"},
    "project_management": {"project", "person"},
    "topic_assignment": {"topic", "subject"},
    "competency": {"topic", "subject"},
    "interest": {"topic", "subject"},
    "responsibility": {"topic", "subject"},
}
_PROVENANCE_RELATIONS = frozenset(_RELATION_ROLES) - {
    "project_material",
    "document_contribution",
    "authoring",
}
_PROVENANCE_TYPES = _PROVENANCE_RELATIONS | (frozenset(_ENTITY_KEYS) - {"document"})
_ATTRIBUTES = frozenset(
    {
        "given_name",
        "surname",
        "project_name",
        "title",
        "mail",
        "phone",
        "website",
        "job_title",
    }
)


def _build_given(parameters: dict[str, object]) -> str:
    return "given " + ", ".join(f"${name}: string" for name in parameters) + ";"


def build_annotation_target_pattern(
    target: AnnotationGraphEntity | AnnotationGraphRelation,
) -> tuple[str, str, dict[str, object]]:
    """Return player matches, target declaration, and parameterized identities."""
    if isinstance(target, AnnotationGraphEntity):
        key = _ENTITY_KEYS[target.kind]
        return (
            "",
            f"$target isa {target.kind}, has {key} == $target_id;",
            {"target_id": target.id},
        )
    names = [role.name for role in target.roles]
    if len(set(names)) != len(names) or set(names) != _RELATION_ROLES[target.kind]:
        raise AnnotationPublicationConflict("Annotation relation roles are invalid")
    parameters: dict[str, object] = {}
    players: list[str] = []
    links: list[str] = []
    for index, role in enumerate(target.roles):
        key = _ENTITY_KEYS[role.player.kind]
        name = f"player_{index}"
        parameters[name] = role.player.id
        players.append(f"${name} isa {role.player.kind}, has {key} == ${name}_id;")
        links.append(f"{role.name}: ${name}")
    parameters = {f"{name}_id": value for name, value in parameters.items()}
    declaration = f"$target isa! {target.kind}, links ({', '.join(links)});"
    return "\n".join(players), declaration, parameters


def _build_fact_pattern(fact: AnnotationGraphFact) -> tuple[str, dict[str, object]]:
    players, declaration, parameters = build_annotation_target_pattern(fact.target)
    pattern = players + declaration
    if fact.attribute is not None:
        if fact.attribute not in _ATTRIBUTES or fact.value is None:
            raise AnnotationPublicationConflict("Annotation attribute is invalid")
        parameters["value"] = fact.value
        pattern += f"$target has {fact.attribute} == $value;"
    if fact.metadata_key is not None:
        if fact.value is None:
            raise AnnotationPublicationConflict("Annotation metadata has no value")
        parameters.update(metadata_key=fact.metadata_key, value=fact.value)
        pattern += """$metadata isa annotated_metadata, links (subject: $target),
            has metadata_key == $metadata_key, has metadata_value == $value;"""
    return pattern, parameters


def _fact_exists(transaction: Transaction, fact: AnnotationGraphFact) -> bool:
    pattern, parameters = _build_fact_pattern(fact)
    return (
        next(
            rows(
                transaction,
                f"{_build_given(parameters)} match {pattern} select $target;",
                [parameters],
            ),
            None,
        )
        is not None
    )


def find_existing_annotation_facts(
    transaction: Transaction, facts: Sequence[AnnotationGraphFact]
) -> frozenset[AnnotationGraphFact]:
    return frozenset(fact for fact in facts if _fact_exists(transaction, fact))


def read_annotation_provenance(
    transaction: Transaction, changes: Sequence[AnnotationGraphChange]
) -> frozenset[tuple[str, str]]:
    provenance: set[tuple[str, str]] = set()
    for target in {change.fact.target for change in changes}:
        if target.kind not in _PROVENANCE_TYPES:
            continue
        players, declaration, parameters = build_annotation_target_pattern(target)
        for row in rows(
            transaction,
            f"""{_build_given(parameters)} match {players}{declaration}
                $target has provenance_id $provenance;
                select $target, $provenance;""",
            [parameters],
        ):
            concept, identifier = row.get("target"), row.get("provenance")
            if concept is None or identifier is None:
                raise RuntimeError("Annotation graph provenance is incomplete")
            graph_type = (
                concept.as_entity().get_type()
                if isinstance(target, AnnotationGraphEntity)
                else concept.as_relation().get_type()
            )
            provenance.add(
                (graph_type.get_label(), identifier.as_attribute().get_string())
            )
    return frozenset(provenance)


def _build_relation_provenance(target: AnnotationGraphRelation) -> str:
    return stable_graph_id(
        "annotation_relation",
        annotation_graph_relation_adapter.dump_json(target).decode("utf-8"),
    )


def _delete_fact(transaction: Transaction, fact: AnnotationGraphFact) -> None:
    pattern, parameters = _build_fact_pattern(fact)
    if fact.metadata_key is not None:
        deletion = "$metadata;"
    elif fact.attribute is not None:
        pattern += f"$target has {fact.attribute} $attribute; $attribute == $value;"
        deletion = "has $attribute of $target;"
    elif isinstance(fact.target, AnnotationGraphRelation):
        if fact.target.kind in _PROVENANCE_RELATIONS:
            parameters["owned_id"] = _build_relation_provenance(fact.target)
            pattern += "$target has provenance_id == $owned_id;"
        deletion = "$target;"
    else:
        if fact.target.kind == "document":
            return
        pattern += "not { $relation links ($target); };"
        deletion = "$target;"
    execute(
        transaction,
        f"{_build_given(parameters)} match {pattern} delete {deletion}",
        [parameters],
    )


def _ensure_entity(transaction: Transaction, change: AnnotationGraphChange) -> None:
    fact = change.fact
    target = fact.target
    if not isinstance(target, AnnotationGraphEntity):
        raise AnnotationPublicationConflict("Expected an entity fact")
    if _fact_exists(transaction, fact):
        return
    if not change.create or target.kind in {"document", "organization"}:
        raise AnnotationPublicationConflict("Referenced graph entity no longer exists")
    key = "project_id_manual" if target.kind == "project" else _ENTITY_KEYS[target.kind]
    declaration = f"$target isa {target.kind}, has {key} == $id"
    parameters: dict[str, object] = {"id": target.id}
    if key != "provenance_id":
        identifier = target.id
        if target.kind == "topic":
            identifier = stable_graph_id("topic", target.id)
        elif target.kind == "project":
            identifier = stable_graph_id("project", "manual", target.id)
        parameters["provenance"] = identifier
        declaration += ", has provenance_id == $provenance"
    execute(
        transaction,
        f"{_build_given(parameters)} insert {declaration};",
        [parameters],
    )


def _ensure_relation(
    transaction: Transaction,
    change: AnnotationGraphChange,
    read_only_cards: frozenset[str],
) -> None:
    fact = change.fact
    target = fact.target
    if not isinstance(target, AnnotationGraphRelation):
        raise AnnotationPublicationConflict("Expected a relation fact")
    if _fact_exists(transaction, fact):
        return
    if not change.create:
        raise AnnotationPublicationConflict(
            "Referenced graph relation no longer exists"
        )
    if target.kind == "contact_channel":
        card = next(role.player for role in target.roles if role.name == "information")
        channel = next(
            rows(
                transaction,
                """given $id: string;
                match $card isa contact_card, has provenance_id == $id;
                  $channel isa contact_channel, links (information: $card);
                select $channel;""",
                [{"id": card.id}],
            ),
            None,
        )
        if channel is not None or card.id in read_only_cards:
            raise AnnotationPublicationConflict(
                "Existing contact card must retain its unique contact channel"
            )
    for role in target.roles:
        if not _fact_exists(transaction, AnnotationGraphFact(target=role.player)):
            raise AnnotationPublicationConflict(
                "Annotation role player no longer exists"
            )
    players, declaration, parameters = build_annotation_target_pattern(target)
    declaration = declaration.replace("isa!", "isa")
    if target.kind in _PROVENANCE_RELATIONS:
        parameters["owned_id"] = _build_relation_provenance(target)
        declaration = (
            declaration.removesuffix(";") + ", has provenance_id == $owned_id;"
        )
    execute(
        transaction,
        f"{_build_given(parameters)} match {players} insert {declaration}",
        [parameters],
    )


def _ensure_attribute(transaction: Transaction, change: AnnotationGraphChange) -> None:
    fact = change.fact
    if fact.attribute not in _ATTRIBUTES or fact.value is None:
        raise AnnotationPublicationConflict("Annotation attribute is invalid")
    players, declaration, parameters = build_annotation_target_pattern(fact.target)
    pattern = players + declaration
    if not _fact_exists(transaction, AnnotationGraphFact(target=fact.target)):
        raise AnnotationPublicationConflict(
            "Annotation attribute target no longer exists"
        )
    for row in rows(
        transaction,
        f"{_build_given(parameters)} match {pattern} $target has {fact.attribute} $existing; select $existing;",
        [parameters],
    ):
        existing = row.get("existing")
        if existing is None or existing.as_attribute().get_string() != fact.value:
            raise AnnotationPublicationConflict(
                "Annotation would replace an existing graph attribute"
            )
    if _fact_exists(transaction, fact):
        return
    if not change.create:
        raise AnnotationPublicationConflict(
            "Referenced graph attribute no longer exists"
        )
    parameters["value"] = fact.value
    execute(
        transaction,
        f"{_build_given(parameters)} match {pattern} insert $target has {fact.attribute} == $value;",
        [parameters],
    )


def _ensure_metadata(
    transaction: Transaction,
    change: AnnotationGraphChange,
    editor_id: str,
    edited_at: datetime,
) -> None:
    fact = change.fact
    if fact.value is None or (
        not change.create and not _fact_exists(transaction, fact)
    ):
        raise AnnotationPublicationConflict(
            "Referenced graph metadata no longer exists"
        )
    if not _fact_exists(transaction, AnnotationGraphFact(target=fact.target)):
        raise AnnotationPublicationConflict(
            "Annotation metadata target no longer exists"
        )
    players, declaration, parameters = build_annotation_target_pattern(fact.target)
    parameters.update(
        metadata_key=fact.metadata_key, value=fact.value, editor_id=editor_id
    )
    given = _build_given(parameters).removesuffix(";") + ", $edited_at: datetime-tz;"
    parameters["edited_at"] = to_annotation_timestamp(edited_at)
    execute(
        transaction,
        f"""{given} match {players}{declaration}
          $editor isa person, has person_id == $editor_id;
        put $metadata isa annotated_metadata, links (subject: $target),
          has metadata_key == $metadata_key, has metadata_value == $value;
        update $metadata links (annotater: $editor), has edited_at == $edited_at;""",
        [parameters],
    )


def _get_fact_phase(fact: AnnotationGraphFact) -> int:
    if fact.metadata_key is not None:
        return 3
    if fact.attribute is not None:
        return 2
    return 0 if isinstance(fact.target, AnnotationGraphEntity) else 1


def apply_annotation_facts(
    transaction: Transaction,
    changes: Sequence[AnnotationGraphChange],
    removals: Sequence[AnnotationGraphFact],
    *,
    file: AnnotationPublicationFile | None,
    edited_by: str,
    edited_at: datetime,
) -> None:
    read_only_cards = frozenset(
        change.fact.target.id
        for change in changes
        if isinstance(change.fact.target, AnnotationGraphEntity)
        and change.fact.target.kind == "contact_card"
        and not change.create
    )
    for fact in sorted(removals, key=_get_fact_phase, reverse=True):
        _delete_fact(transaction, fact)
    if file is not None:
        _ensure_publication_document(transaction, file)
    editor_id = (
        ensure_annotation_editor(transaction, edited_by)
        if any(change.fact.metadata_key is not None for change in changes)
        else None
    )
    for change in sorted(changes, key=lambda change: _get_fact_phase(change.fact)):
        phase = _get_fact_phase(change.fact)
        if phase == 0:
            _ensure_entity(transaction, change)
        elif phase == 1:
            _ensure_relation(transaction, change, read_only_cards)
        elif phase == 2:
            _ensure_attribute(transaction, change)
        elif editor_id is not None:
            _ensure_metadata(transaction, change, editor_id, edited_at)


def _ensure_publication_document(
    transaction: Transaction, file: AnnotationPublicationFile
) -> None:
    identity = json.dumps(
        [file.drive_id, file.item_id], ensure_ascii=False, separators=(",", ":")
    )
    document = AnnotationGraphFact(
        target=AnnotationGraphEntity(kind="document", id=identity)
    )
    if not _fact_exists(transaction, document):
        execute(
            transaction,
            """given $id: string, $drive: string, $item: string, $filename: string;
            insert $document isa document, has document_id == $id,
              has drive_id == $drive, has item_id == $item,
              has file_name == $filename;""",
            [
                {
                    "id": identity,
                    "drive": file.drive_id,
                    "item": file.item_id,
                    "filename": file.file_name,
                }
            ],
        )
