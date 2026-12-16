"""Dependencies for the FastAPI routes."""

from typing import Annotated, Literal, overload

from fastapi import Depends, HTTPException
from msgraph.graph_service_client import GraphServiceClient
from psycopg_pool import AsyncConnectionPool

from config import config
from domain.models.ubwfris import IbRow, RhaRow
from domain.ports.async_operations import AsyncOperations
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
from infrastructure.annotations.publication.publisher import AnnotationPublisherPostgres
from infrastructure.annotations.standalone import StandaloneAnnotationStorePostgres
from infrastructure.annotations.store import AnnotationStorePostgres
from infrastructure.employees.name_source import EmployeeNameSourceMsGraph
from infrastructure.employees.store.writer import EmployeeWriterTypeDb
from infrastructure.operation_run_store import OperationRunReaderPostgres
from infrastructure.shared.async_operations import AsyncOperationsAnyIO
from infrastructure.ubwfris.parser.ib_parser import UbwfrisIbExcelParser
from infrastructure.ubwfris.parser.rha_parser import UbwfrisRhaExcelParser
from infrastructure.ubwfris.store.typedb import UbwfrisWriterTypeDb
from state import get_application_state


def get_employee_source() -> EmployeeSource:
    return get_application_state().employee_source


def get_postgres_pool() -> AsyncConnectionPool:
    return get_application_state().postgres_pool


def get_annotation_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> AnnotationStorePostgres:
    return AnnotationStorePostgres(pool)


def get_standalone_annotation_store(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> StandaloneAnnotationStorePostgres:
    return StandaloneAnnotationStorePostgres(pool)


def get_annotation_entity_search() -> AnnotationEntitySearchTypeDb:
    return get_application_state().annotation_entity_search


def get_annotation_publisher() -> AnnotationPublisherPostgres:
    return get_application_state().annotation_publisher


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
) -> EmployeeWriter:
    return EmployeeWriterTypeDb(pool, get_application_state().employee_profiles)


def get_employee_data_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> EmployeeDataDeleter:
    return EmployeeWriterTypeDb(pool, get_application_state().employee_profiles)


def get_ubwfris_ib_parser() -> UbwfrisParser[IbRow]:
    return UbwfrisIbExcelParser()


def get_ubwfris_rha_parser() -> UbwfrisParser[RhaRow]:
    return UbwfrisRhaExcelParser()


@overload
def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    row_type: Literal["ib"],
) -> UbwfrisWriterTypeDb[IbRow]: ...


@overload
def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    row_type: Literal["rha"],
) -> UbwfrisWriterTypeDb[RhaRow]: ...


def _create_ubwfris_writer(
    pool: AsyncConnectionPool,
    row_type: Literal["ib", "rha"],
) -> UbwfrisWriterTypeDb[IbRow] | UbwfrisWriterTypeDb[RhaRow]:
    state = get_application_state()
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
) -> UbwfrisWriter[IbRow]:
    return _create_ubwfris_writer(pool, "ib")


def get_ubwfris_rha_writer(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> UbwfrisWriter[RhaRow]:
    return _create_ubwfris_writer(pool, "rha")


def get_ubwfris_ib_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> UbwfrisSnapshotDeleter:
    return _create_ubwfris_writer(pool, "ib")


def get_ubwfris_rha_deleter(
    pool: Annotated[AsyncConnectionPool, Depends(get_postgres_pool)],
) -> UbwfrisSnapshotDeleter:
    return _create_ubwfris_writer(pool, "rha")


def get_document_source() -> DocumentSource:
    return get_application_state().document_source


def get_document_ingestion_store() -> DocumentWriter:
    return get_application_state().document_ingestion_store


def get_document_content_processor() -> ContentProcessor:
    return get_application_state().docling_content_processor


def get_document_vectorizer() -> DocumentVectorizer:
    return get_application_state().document_vectorizer


def get_document_vector_store() -> DocumentVectorStore:
    return get_application_state().document_vector_store


def get_ingested_document_store() -> IngestedDocumentStore:
    return get_application_state().ingested_document_store


def get_group_drive_source() -> GroupDriveSource:
    return get_application_state().document_source


def get_graph_client() -> GraphServiceClient:
    return get_application_state().graph_client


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


def get_async_operations() -> AsyncOperations:
    return AsyncOperationsAnyIO()
