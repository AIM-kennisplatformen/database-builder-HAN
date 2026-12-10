from dataclasses import dataclass
from typing import Literal

from typedb.driver import Transaction, TransactionType

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import rows

type AnnotationNamedEntityKind = Literal[
    "person", "project", "topic", "organization", "contact_card"
]
type AnnotationEntitySearchKind = AnnotationNamedEntityKind | Literal["document"]


@dataclass(frozen=True)
class AnnotationEntityMatch:
    id: str
    label: str


@dataclass(frozen=True)
class AnnotationDocumentMatch(AnnotationEntityMatch):
    drive_id: str
    item_id: str


_PERSON_NAME_PATTERN = """
    { $person has display_name $display; let $label = $display + ""; }
    or {
        $person has given_name $given, has surname $surname;
        let $label = $given + " " + $surname;
    }
    or {
        $person has given_name $given_only;
        not { $person has surname $_; };
        let $label = $given_only + "";
    }
    or {
        $person has surname $surname_only;
        not { $person has given_name $_; };
        let $label = $surname_only + "";
    };
"""

_SEARCH_PATTERNS: dict[AnnotationNamedEntityKind, str] = {
    "person": "$person isa person, has person_id $key;" + _PERSON_NAME_PATTERN,
    "project": """
        $project isa project, has project_id $key, has project_name $name;
        let $label = $name + "";
    """,
    "topic": """
        $topic isa topic, has topic_name $key;
        let $label = $key + "";
    """,
    "organization": """
        $organization isa organization, has provenance_id $key, has organization_name $name;
        let $label = $name + "";
    """,
    "contact_card": f"""
        $card isa contact_card, has provenance_id $key;
        $channel isa contact_channel, links (information: $card, contactable: $owner);
        {{ $owner isa person; $owner is $person; {_PERSON_NAME_PATTERN} }}
        or {{ $owner has project_name $project_name; let $label = $project_name + ""; }}
        or {{ $owner has organization_name $organization_name; let $label = $organization_name + ""; }};
    """,
}


def _read_entity_matches(
    transaction: Transaction,
    kind: AnnotationNamedEntityKind,
    term: str,
    limit: int,
) -> list[AnnotationEntityMatch]:
    query = f"""given $term: string;
    match
        {_SEARCH_PATTERNS[kind]}
        $label contains $term;
        let $id = $key + "";
    select $id, $label;
    reduce $match_label = min($label) groupby $id;
    sort $match_label, $id;
    limit {limit};"""
    matches: list[AnnotationEntityMatch] = []
    for row in rows(transaction, query, [{"term": term}]):
        id_concept, label_concept = row.get("id"), row.get("match_label")
        if id_concept is None or label_concept is None:
            raise RuntimeError(
                "The entity search returned a row without an ID or label"
            )
        matches.append(
            AnnotationEntityMatch(
                id=id_concept.as_value().get_string(),
                label=label_concept.as_value().get_string(),
            )
        )
    return matches


def _read_document_matches(
    transaction: Transaction,
    term: str,
    drive_ids: tuple[str, ...],
    offset: int,
    limit: int,
) -> list[AnnotationDocumentMatch]:
    query = f"""given $term: string, $allowed_drive: string;
    match
        $document isa document, has document_id $id, has drive_id $drive,
            has item_id $item, has file_name $filename;
        $drive == $allowed_drive;
        {{ $document has title $title; let $label = $title + ""; }}
        or {{ not {{ $document has title $_; }}; let $label = $filename + ""; }};
        {{ $label contains $term; }} or {{ $filename contains $term; }};
    select $id, $label, $drive, $item;
    distinct;
    sort $label, $id;
    offset {offset}; limit {limit};"""
    matches: list[AnnotationDocumentMatch] = []
    parameters = [{"term": term, "allowed_drive": drive_id} for drive_id in drive_ids]
    for row in rows(transaction, query, parameters):
        id_concept, label = row.get("id"), row.get("label")
        drive, item = row.get("drive"), row.get("item")
        if id_concept is None or label is None or drive is None or item is None:
            raise RuntimeError("The document search returned an incomplete row")
        matches.append(
            AnnotationDocumentMatch(
                id=id_concept.as_attribute().get_string(),
                label=label.as_value().get_string(),
                drive_id=drive.as_attribute().get_string(),
                item_id=item.as_attribute().get_string(),
            )
        )
    return matches


def _read_entity_by_id(
    transaction: Transaction, kind: AnnotationNamedEntityKind, entity_id: str
) -> AnnotationEntityMatch | None:
    query = f"""given $requested_id: string;
    match
        {_SEARCH_PATTERNS[kind]}
        $key == $requested_id;
    select $label;
    reduce $match_label = min($label);"""
    for row in rows(transaction, query, [{"requested_id": entity_id}]):
        label = row.get("match_label")
        if label is not None:
            return AnnotationEntityMatch(
                id=entity_id, label=label.as_value().get_string()
            )
    return None


def _read_document_by_id(
    transaction: Transaction, entity_id: str, drive_ids: tuple[str, ...]
) -> AnnotationDocumentMatch | None:
    query = """given $requested_id: string, $allowed_drive: string;
    match
        $document isa document, has document_id $id, has drive_id $drive,
            has item_id $item, has file_name $filename;
        $id == $requested_id;
        $drive == $allowed_drive;
        { $document has title $title; let $label = $title + ""; }
        or { not { $document has title $_; }; let $label = $filename + ""; };
    select $label, $drive, $item;
    distinct;
    limit 1;"""
    parameters = [
        {"requested_id": entity_id, "allowed_drive": drive_id} for drive_id in drive_ids
    ]
    for row in rows(transaction, query, parameters):
        label, drive, item = row.get("label"), row.get("drive"), row.get("item")
        if label is None or drive is None or item is None:
            raise RuntimeError("The document lookup returned an incomplete row")
        return AnnotationDocumentMatch(
            id=entity_id,
            label=label.as_value().get_string(),
            drive_id=drive.as_attribute().get_string(),
            item_id=item.as_attribute().get_string(),
        )
    return None


class AnnotationEntitySearchTypeDb:
    def __init__(self, client: TypeDbClient) -> None:
        self._client = client

    async def search(
        self, kind: AnnotationNamedEntityKind, term: str, limit: int
    ) -> list[AnnotationEntityMatch]:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: _read_entity_matches(transaction, kind, term, limit),
        )

    async def search_document_candidates(
        self, term: str, drive_ids: tuple[str, ...], *, offset: int, limit: int
    ) -> list[AnnotationDocumentMatch]:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: _read_document_matches(
                transaction, term, drive_ids, offset, limit
            ),
        )

    async def resolve(
        self, kind: AnnotationNamedEntityKind, entity_id: str
    ) -> AnnotationEntityMatch | None:
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: _read_entity_by_id(transaction, kind, entity_id),
        )

    async def resolve_document(
        self, entity_id: str, drive_ids: tuple[str, ...]
    ) -> AnnotationDocumentMatch | None:
        if not drive_ids:
            return None
        return await self._client.transaction(
            TransactionType.READ,
            lambda transaction: _read_document_by_id(transaction, entity_id, drive_ids),
        )
