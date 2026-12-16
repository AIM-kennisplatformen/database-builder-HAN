"""Process-local services published for the duration of the HAN lifespan."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator

    from msgraph.graph_service_client import GraphServiceClient
    from psycopg_pool import AsyncConnectionPool

    from domain.ports.documents.content_processor import ContentProcessor
    from domain.ports.documents.source import DocumentSource
    from domain.ports.documents.vector_store import (
        DocumentVectorStore,
        IngestedDocumentStore,
    )
    from domain.ports.documents.vectorizer import DocumentVectorizer
    from domain.ports.documents.writer import DocumentWriter
    from domain.ports.employees.source import EmployeeSource
    from domain.ports.expertise.search import ExpertiseSearch
    from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
    from infrastructure.annotations.publication.publisher import (
        AnnotationPublisherPostgres,
    )
    from infrastructure.employees.directory import EmployeeDirectoryTypeDb
    from infrastructure.employees.store.profile_publication import (
        EmployeeProfilePublicationTypeDb,
    )
    from infrastructure.ubwfris.store.workbook_graph import WorkbookGraphTypeDb


@dataclass(frozen=True, slots=True)
class ApplicationState:
    employee_source: EmployeeSource
    graph_client: GraphServiceClient
    postgres_pool: AsyncConnectionPool
    document_source: DocumentSource
    docling_content_processor: ContentProcessor
    document_vectorizer: DocumentVectorizer
    document_vector_store: DocumentVectorStore
    ingested_document_store: IngestedDocumentStore
    document_ingestion_store: DocumentWriter
    employee_directory: EmployeeDirectoryTypeDb
    employee_profiles: EmployeeProfilePublicationTypeDb
    workbook_graph: WorkbookGraphTypeDb
    annotation_entity_search: AnnotationEntitySearchTypeDb
    annotation_publisher: AnnotationPublisherPostgres
    expertise_search: ExpertiseSearch | None = None


_state: ApplicationState | None = None


def get_application_state() -> ApplicationState:
    state = _state
    if state is None:
        raise RuntimeError("HAN application state is unavailable")
    return state


@contextmanager
def use_application_state(state: ApplicationState) -> Generator[None]:
    global _state
    if _state is not None:
        raise RuntimeError("HAN application state is already initialized")
    _state = state
    try:
        yield
    finally:
        _state = None
