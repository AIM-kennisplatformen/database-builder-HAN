from typing import Annotated, Literal, Protocol, overload

from fastapi import Depends, HTTPException
from fastapi.requests import Request
from msgraph.graph_service_client import GraphServiceClient
from psycopg_pool import AsyncConnectionPool

from config import config
from domain.models.ubwfris import IbRow, RhaRow
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.group_drive_source import GroupDriveSource
from domain.ports.documents.source import DocumentSource
from domain.ports.documents.vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.vectorizer import DocumentVectorizer
from domain.ports.documents.writer import DocumentWriter
from domain.ports.employees.source import EmployeeSource
from domain.ports.employees.store import EmployeeDataDeleter, EmployeeWriter
from domain.ports.operation_run_store import OperationRunReader
from domain.ports.ubwfris.parser import UbwfrisParser
from domain.ports.ubwfris.store import UbwfrisSnapshotDeleter, UbwfrisWriter
from domain.use_cases.employee_resolution import EmployeeResolver
from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
from infrastructure.annotations.project import ProjectAnnotationStorePostgres
from infrastructure.annotations.publisher import AnnotationPublisherPostgres
from infrastructure.annotations.store import AnnotationStorePostgres
from infrastructure.annotations.workspace import StandaloneAnnotationStorePostgres
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.name_source import EmployeeNameSourceMsGraph
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.employees.store.typedb import EmployeeWriterTypeDb
from infrastructure.operation_run_store import OperationRunReaderPostgres
from infrastructure.ubwfris.parser.ib_parser import UbwfrisIbExcelParser
from infrastructure.ubwfris.parser.rha_parser import UbwfrisRhaExcelParser
from infrastructure.ubwfris.store.typedb import UbwfrisWriterTypeDb
from infrastructure.ubwfris.store.workbook_graph import WorkbookGraphTypeDb


class ApplicationState(Protocol):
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


def _state(request: Request) -> ApplicationState:
    return request.app.state


def get_employee_source(request: Request) -> EmployeeSource:
    return _state(request).employee_source


def get_postgres_pool(request: Request) -> AsyncConnectionPool:
    return _state(request).postgres_pool


def get_annotation_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> AnnotationStorePostgres:
    return AnnotationStorePostgres(pool)


def get_standalone_annotation_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> StandaloneAnnotationStorePostgres:
    return StandaloneAnnotationStorePostgres(pool)


def get_annotation_entity_search(request: Request) -> AnnotationEntitySearchTypeDb:
    return _state(request).annotation_entity_search


def get_annotation_publisher(request: Request) -> AnnotationPublisherPostgres:
    return _state(request).annotation_publisher


def get_project_annotation_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> ProjectAnnotationStorePostgres:
    return ProjectAnnotationStorePostgres(pool)


def get_operation_run_reader(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> OperationRunReader:
    return OperationRunReaderPostgres(pool)


def get_employee_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> EmployeeWriter:
    return EmployeeWriterTypeDb(pool, _state(request).employee_profiles)


def get_employee_data_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> EmployeeDataDeleter:
    return EmployeeWriterTypeDb(pool, _state(request).employee_profiles)


def get_ubwfris_ib_parser() -> UbwfrisParser[IbRow]:
    return UbwfrisIbExcelParser()


def get_ubwfris_rha_parser() -> UbwfrisParser[RhaRow]:
    return UbwfrisRhaExcelParser()


@overload
def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    request: Request,
    row_type: Literal["ib"],
) -> UbwfrisWriterTypeDb[IbRow]: ...


@overload
def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    request: Request,
    row_type: Literal["rha"],
) -> UbwfrisWriterTypeDb[RhaRow]: ...


def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    request: Request,
    row_type: Literal["ib", "rha"],
) -> UbwfrisWriterTypeDb[IbRow] | UbwfrisWriterTypeDb[RhaRow]:
    state = _state(request)
    writer_type = (
        UbwfrisWriterTypeDb[IbRow] if row_type == "ib" else UbwfrisWriterTypeDb[RhaRow]
    )
    return writer_type(
        pool,
        state.workbook_graph,
        EmployeeResolver(
            state.employee_directory, EmployeeNameSourceMsGraph(state.graph_client)
        ),
        row_type,
        EmployeeWriterTypeDb(pool, state.employee_profiles).recover_publications,
    )


def get_ubwfris_ib_writer(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> UbwfrisWriter[IbRow]:
    return _create_ubwfris_writer(pool, request, "ib")


def get_ubwfris_rha_writer(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> UbwfrisWriter[RhaRow]:
    return _create_ubwfris_writer(pool, request, "rha")


def get_ubwfris_ib_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> UbwfrisSnapshotDeleter:
    return _create_ubwfris_writer(pool, request, "ib")


def get_ubwfris_rha_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
    request: Request,
) -> UbwfrisSnapshotDeleter:
    return _create_ubwfris_writer(pool, request, "rha")


def get_document_source(request: Request) -> DocumentSource:
    return _state(request).document_source


def get_document_ingestion_store(request: Request) -> DocumentWriter:
    return _state(request).document_ingestion_store


def get_document_content_processor(request: Request) -> ContentProcessor:
    return _state(request).docling_content_processor


def get_document_vectorizer(request: Request) -> DocumentVectorizer:
    return _state(request).document_vectorizer


def get_document_vector_store(request: Request) -> DocumentVectorStore:
    return _state(request).document_vector_store


def get_ingested_document_store(request: Request) -> IngestedDocumentStore:
    return _state(request).ingested_document_store


def get_group_drive_source(request: Request) -> GroupDriveSource:
    return _state(request).document_source


def get_graph_client(request: Request) -> GraphServiceClient:
    return _state(request).graph_client


async def get_current_graph_user_id(
    client: Annotated[GraphServiceClient, Depends(get_graph_client)],
) -> str:
    try:
        user = await client.me.get()
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Unable to identify the current Graph user"
        ) from exc
    if user is None or not user.id:
        raise HTTPException(status_code=503, detail="Graph returned no current user ID")
    return user.id


def require_employee_delete_enabled() -> None:
    if not config.delete_endpoints.employee:
        raise HTTPException(status_code=404)


def require_ubwfris_delete_enabled() -> None:
    if not config.delete_endpoints.ubwfris:
        raise HTTPException(status_code=404)
