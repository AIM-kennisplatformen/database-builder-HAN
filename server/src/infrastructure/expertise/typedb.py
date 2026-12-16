"""Read published expertise relationships from TypeDB within the reader's scope."""

import json
from collections import defaultdict
from dataclasses import replace
from itertools import batched
from typing import cast, override

from anyio import CapacityLimiter, create_task_group
from msgraph.graph_service_client import GraphServiceClient
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.exceptions.expertise_errors import ExpertiseReaderMismatch
from domain.models.annotations.publication import (
    AnnotationGraphFact,
    AnnotationGraphRelation,
)
from domain.models.expertise import (
    ExpertiseLink,
    ExpertiseNode,
    ExpertiseNodeKind,
    TopicRelationship,
)
from domain.ports.expertise.search import (
    ExpertiseEvidence,
    ExpertiseMatch,
    ExpertisePerson,
    ExpertiseSearch,
    ExpertiseSearchRequest,
    ExpertiseSearchResult,
)
from domain.use_cases.expertise import find_experts
from infrastructure.annotations.graph import build_annotation_target_pattern
from infrastructure.documents.drive_browse_source import (
    DocumentDriveBrowseSourceMsGraph,
)
from infrastructure.expertise.details import read_expertise_details
from infrastructure.shared.postgres.graph_provenance import graph_publication_connection
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import rows
from serialization.annotations import annotation_graph_fact_adapter

type FileKey = tuple[str, str]
type NodeKey = tuple[ExpertiseNodeKind, str]
type Edge = tuple[NodeKey, str, NodeKey]

_RELATION_ROLES: dict[str, tuple[str, str]] = {
    **dict.fromkeys((kind.value for kind in TopicRelationship), ("topic", "subject")),
    "project_material": ("project", "document"),
    "authoring": ("document", "person"),
    "document_contribution": ("document", "person"),
    "project_participation": ("project", "person"),
    "project_management": ("project", "person"),
    "project_structure": ("parent", "child"),
}
_WORKBOOK_MATCHES = {
    "project_structure": """
        $edge isa! project_structure, links (parent: $from, child: $to);
        $from has project_id $from_id; $to has project_id $to_id;
    """,
    "project_management": """
        $edge isa! project_management, links (project: $from, person: $to);
        $from has project_id $from_id; $to has person_id $to_id;
    """,
}


def _document_key(drive: str, item: str) -> str:
    return json.dumps([drive, item], ensure_ascii=False, separators=(",", ":"))


def _orient_edge(source: NodeKey, kind: str, target: NodeKey) -> tuple[Edge, ...]:
    if kind == "project_structure":
        return ((source, "project_child", target), (target, "project_parent", source))
    if kind == "project_material":
        return ((source, kind, target), (target, kind, source))
    return ((source, kind, target),)


async def _load_authorized_facts(
    connection: AsyncConnection, files: dict[FileKey, str], topic: str
) -> list[AnnotationGraphFact]:
    drives = [drive for drive, _ in files]
    items = [item for _, item in files]
    result = await connection.execute(
        """SELECT fact.fact
           FROM annotation_graph_facts AS fact
           JOIN (
               SELECT fact_id FROM annotation_workspace_support
               UNION
               SELECT support.fact_id FROM annotation_graph_support AS support
               JOIN unnest(%s::text[], %s::text[]) AS file(drive_id, item_id)
                   USING (drive_id, item_id)
           ) AS visible USING (fact_id)
           WHERE fact.fact->>'metadata_key' IS NULL
             AND (
                 (fact.fact->'target'->>'kind' = ANY(%s)
                   AND fact.fact->>'attribute' IS NULL
                   AND (NOT (fact.fact->'target'->>'kind' = ANY(%s))
                        OR fact.fact->'target'->'roles' @> %s::jsonb))
                 OR (fact.fact->'target'->>'kind' = ANY(%s)
                     AND fact.fact->>'attribute' = ANY(%s))
             )""",
        (
            drives,
            items,
            [*_RELATION_ROLES, "contact_channel"],
            [kind.value for kind in TopicRelationship],
            json.dumps([{"name": "topic", "player": {"kind": "topic", "id": topic}}]),
            ["person", "project", "document", "contact_card"],
            [
                "given_name",
                "surname",
                "project_name",
                "title",
                "mail",
                "phone",
                "website",
            ],
        ),
    )
    return [
        annotation_graph_fact_adapter.validate_python(row[0])
        for row in await result.fetchall()
    ]


def _read_annotation_edges(
    transaction: Transaction,
    relations: list[AnnotationGraphRelation],
    document_names: dict[str, str],
) -> set[Edge]:
    queries: dict[str, list[tuple[dict[str, object], tuple[Edge, ...]]]] = defaultdict(
        list
    )
    for relation in relations:
        players = {role.name: role.player for role in relation.roles}
        if any(
            player.kind == "document" and player.id not in document_names
            for player in players.values()
        ):
            continue
        from_role, to_role = _RELATION_ROLES[relation.kind]
        source, target = players[from_role], players[to_role]
        endpoints = (
            cast(NodeKey, (source.kind, source.id)),
            cast(NodeKey, (target.kind, target.id)),
        )
        pattern, declaration, parameters = build_annotation_target_pattern(relation)
        given = ", ".join(f"${key}: string" for key in parameters)
        query = f"given {given}, $input: integer; match {pattern}{declaration} select $input;"
        queries[query].append(
            (parameters, _orient_edge(endpoints[0], relation.kind, endpoints[1]))
        )

    edges: set[Edge] = set()
    for query, records in queries.items():
        for batch in batched(records, 200):
            inputs = [
                {**parameters, "input": index}
                for index, (parameters, _) in enumerate(batch)
            ]
            for row in rows(transaction, query, inputs):
                index = row.get("input")
                if index is not None:
                    edges.update(batch[index.as_value().get_integer()][1])
    return edges


def _read_workbook_edges(
    transaction: Transaction, workbook: dict[str, list[str]]
) -> set[Edge]:
    edges: set[Edge] = set()
    for kind, ids in workbook.items():
        query = f"""given $id: string;
        match {_WORKBOOK_MATCHES[kind]} $edge has provenance_id == $id;
        select $from_id, $to_id;"""
        target_kind: ExpertiseNodeKind = (
            "person" if kind == "project_management" else "project"
        )
        for batch in batched(ids, 200):
            for row in rows(transaction, query, [{"id": id_} for id_ in batch]):
                source, target = row.get("from_id"), row.get("to_id")
                if source is not None and target is not None:
                    edges.update(
                        _orient_edge(
                            ("project", source.as_attribute().get_string()),
                            kind,
                            (target_kind, target.as_attribute().get_string()),
                        )
                    )
    return edges


def _rank_expertise(
    transaction: Transaction,
    request: ExpertiseSearchRequest,
    facts: list[AnnotationGraphFact],
    workbook: dict[str, list[str]],
    files: dict[FileKey, str],
    directory_channels: set[str],
) -> ExpertiseSearchResult:
    document_names = {_document_key(*key): name for key, name in files.items()}
    relations = [
        fact.target
        for fact in facts
        if isinstance(fact.target, AnnotationGraphRelation)
        and fact.target.kind in _RELATION_ROLES
    ]
    edges = _read_annotation_edges(transaction, relations, document_names)
    edges.update(_read_workbook_edges(transaction, workbook))

    ranked = find_experts(
        request,
        (
            ExpertiseLink(
                source=ExpertiseNode(kind=source[0], id=source[1]),
                relationship=relationship,
                target=ExpertiseNode(kind=target[0], id=target[1]),
            )
            for source, relationship, target in edges
        ),
    )
    if not ranked:
        return ExpertiseSearchResult(topic=request.topic, matches=[])
    details = read_expertise_details(
        transaction,
        (
            (node.kind, node.id)
            for match in ranked
            for step in match.path
            for node in (step.source, step.target)
        ),
        document_names,
        facts,
        directory_channels,
    )
    matches = [
        ExpertiseMatch(
            person=cast(ExpertisePerson, details["person", match.person.id]),
            score=match.score,
            path=tuple(
                ExpertiseEvidence(
                    source=details[step.source.kind, step.source.id],
                    relationship=step.relationship,
                    target=details[step.target.kind, step.target.id],
                )
                for step in match.path
            ),
        )
        for match in ranked
    ]
    return ExpertiseSearchResult(topic=request.topic, matches=matches)


class ExpertiseSearchTypeDb(ExpertiseSearch):
    def __init__(
        self,
        typedb: TypeDbClient,
        pool: AsyncConnectionPool,
        reader: GraphServiceClient,
    ) -> None:
        self._typedb = typedb
        self._pool = pool
        self._reader = reader
        self._file_reader = DocumentDriveBrowseSourceMsGraph(reader)
        self._file_checks = CapacityLimiter(8)

    @override
    async def find(
        self, request: ExpertiseSearchRequest, user_id: str
    ) -> ExpertiseSearchResult:
        user = await self._reader.me.get()
        if user is None or user.id != user_id:
            raise ExpertiseReaderMismatch(
                "The Microsoft Graph reader must match the Studio user"
            )

        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                "SELECT drive_id, item_id FROM annotation_publications"
            )
            keys = cast(list[FileKey], await cursor.fetchall())
        files: dict[FileKey, str] = {}

        async def verify_file(drive: str, item: str) -> None:
            async with self._file_checks:
                name = await self._file_reader.get_accessible_file_name(drive, item)
            if name:
                files[drive, item] = name

        async with create_task_group() as tasks:
            for drive, item in keys:
                tasks.start_soon(verify_file, drive, item)

        async with graph_publication_connection(self._pool) as connection:
            facts = await _load_authorized_facts(connection, files, request.topic)
            cursor = await connection.execute(
                """SELECT DISTINCT fact_type, fact_id FROM graph_provenance
                   WHERE source_type IN ('ubwfris.ib', 'ubwfris.rha')
                     AND fact_type = ANY(%s)""",
                (list(_WORKBOOK_MATCHES),),
            )
            workbook: dict[str, list[str]] = defaultdict(list)
            for kind, fact_id in await cursor.fetchall():
                workbook[kind].append(fact_id)
            cursor = await connection.execute(
                """SELECT DISTINCT fact_id FROM graph_provenance
                   WHERE source_type = 'microsoft_graph' AND fact_type = 'contact_channel'"""
            )
            directory_channels = {fact_id for (fact_id,) in await cursor.fetchall()}
            result = await self._typedb.transaction(
                TransactionType.READ,
                lambda tx: _rank_expertise(
                    tx, request, facts, workbook, files, directory_channels
                ),
            )
        return replace(
            result,
            document_coverage="partial" if len(files) < len(keys) else "complete",
        )
