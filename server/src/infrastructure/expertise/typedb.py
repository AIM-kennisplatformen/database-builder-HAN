"""Read published expertise relationships from TypeDB within the reader's scope."""

import json
from dataclasses import replace
from typing import cast, override

from anyio import CapacityLimiter, create_task_group
from msgraph.graph_service_client import GraphServiceClient
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool
from typedb.driver import Transaction, TransactionType

from domain.exceptions.expertise_errors import ExpertiseReaderMismatch
from domain.models.annotations.publication import AnnotationGraphFact
from domain.models.expertise import ExpertiseLink
from domain.ports.expertise.search import (
    ExpertiseEvidence,
    ExpertiseMatch,
    ExpertisePerson,
    ExpertiseSearch,
    ExpertiseSearchRequest,
    ExpertiseSearchResult,
)
from domain.use_cases.expertise import find_experts
from infrastructure.documents.drive_browse_source import (
    DocumentDriveBrowseSourceMsGraph,
)
from infrastructure.expertise.candidates import (
    PROFILE_RELATIONSHIPS,
    WORKBOOK_RELATIONSHIPS,
    ExpertiseCandidate,
    read_expertise_candidates,
)
from infrastructure.expertise.details import read_expertise_details
from infrastructure.shared.postgres.graph_provenance import graph_publication_connection
from infrastructure.shared.typedb.client import TypeDbClient
from serialization.annotations import annotation_graph_fact_adapter

type FileKey = tuple[str, str]


def _document_key(drive: str, item: str) -> str:
    return json.dumps([drive, item], ensure_ascii=False, separators=(",", ":"))


async def _load_authorized_facts(
    connection: AsyncConnection,
    files: dict[FileKey, str],
    annotation_fact_ids: set[str],
) -> dict[str, AnnotationGraphFact]:
    drives = [drive for drive, _ in files]
    items = [item for _, item in files]
    result = await connection.execute(
        """SELECT fact.fact_id, fact.fact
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
                 fact.fact_id = ANY(%s)
                 OR (fact.fact->'target'->>'kind' = 'contact_channel'
                     AND fact.fact->>'attribute' IS NULL)
                 OR (fact.fact->'target'->>'kind' = ANY(%s)
                     AND fact.fact->>'attribute' = ANY(%s))
             )""",
        (
            drives,
            items,
            list(annotation_fact_ids),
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
    return {
        fact_id: annotation_graph_fact_adapter.validate_python(fact)
        for fact_id, fact in await result.fetchall()
    }


async def _load_imported_provenance(
    connection: AsyncConnection, candidates: set[ExpertiseCandidate]
) -> set[tuple[str, str]]:
    fact_ids = {
        candidate.provenance[1]
        for candidate in candidates
        if candidate.provenance is not None
    }
    cursor = await connection.execute(
        """SELECT DISTINCT fact_type, fact_id FROM graph_provenance
           WHERE fact_id = ANY(%s)
             AND ((source_type IN ('ubwfris.ib', 'ubwfris.rha') AND fact_type = ANY(%s))
                  OR (source_type = 'microsoft_graph' AND fact_type = ANY(%s)))""",
        (list(fact_ids), list(WORKBOOK_RELATIONSHIPS), list(PROFILE_RELATIONSHIPS)),
    )
    return {(kind, fact_id) for kind, fact_id in await cursor.fetchall()}


def _select_authorized_links(
    candidates: set[ExpertiseCandidate],
    annotation_fact_ids: set[str],
    imported_provenance: set[tuple[str, str]],
    document_names: dict[str, str],
) -> set[ExpertiseLink]:
    return {
        candidate.link
        for candidate in candidates
        if (
            candidate.annotation_fact_id in annotation_fact_ids
            or candidate.provenance in imported_provenance
        )
        and all(
            node.kind != "document" or node.id in document_names
            for node in (candidate.link.source, candidate.link.target)
        )
    }


def _rank_expertise(
    transaction: Transaction,
    request: ExpertiseSearchRequest,
    links: set[ExpertiseLink],
    document_names: dict[str, str],
    facts: list[AnnotationGraphFact],
    directory_channels: set[str],
) -> ExpertiseSearchResult:
    ranked = find_experts(request, links)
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

        async with graph_publication_connection(self._pool) as connection:
            candidates = await self._typedb.transaction(
                TransactionType.READ,
                lambda tx: read_expertise_candidates(tx, request),
            )
            cursor = await connection.execute(
                "SELECT drive_id, item_id FROM annotation_publications"
            )
            keys = cast(list[FileKey], await cursor.fetchall())
            files = await self._read_accessible_files(keys)
            coverage = "partial" if len(files) < len(keys) else "complete"
            if not candidates:
                return ExpertiseSearchResult(
                    topic=request.topic, matches=[], document_coverage=coverage
                )

            facts = await _load_authorized_facts(
                connection,
                files,
                {candidate.annotation_fact_id for candidate in candidates},
            )
            imported_provenance = await _load_imported_provenance(
                connection, candidates
            )
            document_names = {_document_key(*key): name for key, name in files.items()}
            links = _select_authorized_links(
                candidates, set(facts), imported_provenance, document_names
            )
            cursor = await connection.execute(
                """SELECT DISTINCT fact_id FROM graph_provenance
                   WHERE source_type = 'microsoft_graph' AND fact_type = 'contact_channel'"""
            )
            directory_channels = {fact_id for (fact_id,) in await cursor.fetchall()}
            result = await self._typedb.transaction(
                TransactionType.READ,
                lambda tx: _rank_expertise(
                    tx,
                    request,
                    links,
                    document_names,
                    list(facts.values()),
                    directory_channels,
                ),
            )
        return replace(result, document_coverage=coverage)

    async def _read_accessible_files(self, keys: list[FileKey]) -> dict[FileKey, str]:
        files: dict[FileKey, str] = {}

        async def verify_file(drive: str, item: str) -> None:
            async with self._file_checks:
                name = await self._file_reader.get_accessible_file_name(drive, item)
            if name:
                files[drive, item] = name

        async with create_task_group() as tasks:
            for drive, item in keys:
                tasks.start_soon(verify_file, drive, item)
        return files
