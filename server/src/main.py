from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from azure.identity import InteractiveBrowserCredential
from fastapi.applications import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from msgraph.graph_service_client import GraphServiceClient
from openai import AsyncOpenAI
from psycopg.connection_async import AsyncConnection
from psycopg.conninfo import make_conninfo
from psycopg.rows import TupleRow
from psycopg_pool.pool_async import AsyncConnectionPool

from api.routes.documents.router import router as documents_router
from api.routes.employees.router import router as employees_router
from api.routes.operations import router as operations_router
from api.routes.standalone_annotations import router as standalone_annotations_router
from api.routes.ubwfris.snapshots.router import router as ubwfris_snapshots_router
from config import config
from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
from infrastructure.annotations.publisher import AnnotationPublisherPostgres
from infrastructure.documents.content_processor.docling import DoclingContentProcessor
from infrastructure.documents.source import DocumentSourceMsGraph
from infrastructure.documents.vector_store.qdrant import (
    QdrantDocumentVectorStore,
)
from infrastructure.documents.vector_store.qdrant_base import QdrantBase
from infrastructure.documents.vector_store.typedb import (
    TypeDbIngestedDocumentStore,
)
from infrastructure.documents.vectorizer import NebiusDocumentVectorizer
from infrastructure.documents.writer.postgres import DocumentWriterPostgres
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.source import (
    EmployeeSourceMsGraph,
)
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.employees.store.typedb import EmployeeWriterTypeDb
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.ubwfris.store.typedb import interrupt_ubwfris_imports
from infrastructure.ubwfris.store.workbook_graph import WorkbookGraphTypeDb


@asynccontextmanager
async def graph_client() -> AsyncGenerator[GraphServiceClient]:
    credential = InteractiveBrowserCredential(
        tenant_id=config.graph.tenant_id,
        client_id=config.graph.client_id,
        redirect_uri=config.graph.redirect_uri,
    )

    try:
        yield GraphServiceClient(
            credentials=credential,
            scopes=[],
        )
    finally:
        credential.close()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    conninfo = make_conninfo(
        dbname=config.postgres.db,
        user=config.postgres.user,
        password=config.postgres.password,
        host=config.postgres.host,
        port=config.postgres.port,
    )

    async with graph_client() as client:
        pool: AsyncConnectionPool[AsyncConnection[TupleRow]] = AsyncConnectionPool(
            conninfo=conninfo,
            open=False,
        )

        async with AsyncExitStack() as cleanup:
            employee_group = config.graph.employee_group
            app.state.employee_source = EmployeeSourceMsGraph(
                client,
                employee_group.id,
                profile_batch_size=employee_group.profile_batch_size,
                profile_retries=employee_group.profile_retries,
                profile_batch_interval_seconds=employee_group.profile_batch_interval_seconds,
            )
            document_source = DocumentSourceMsGraph(client)
            _ = cleanup.push_async_callback(document_source.aclose)
            app.state.document_source = document_source
            app.state.docling_content_processor = DoclingContentProcessor()
            openai_client = AsyncOpenAI(
                api_key=config.openai.api_key or "missing-openai-api-key",
                base_url=config.openai.host,
                max_retries=0,
                timeout=httpx.Timeout(60.0, connect=10.0),
            )
            document_vectorizer = NebiusDocumentVectorizer(
                openai_client,
                api_key=config.openai.api_key,
                model=config.openai.embedding_model,
                dimension=config.openai.embedding_dimension,
            )
            _ = cleanup.push_async_callback(document_vectorizer.aclose)
            app.state.document_vectorizer = document_vectorizer
            qdrant_base = QdrantBase()
            _ = cleanup.push_async_callback(qdrant_base.aclose)
            app.state.document_vector_store = QdrantDocumentVectorStore(qdrant_base)
            typedb_client = TypeDbClient()
            _ = cleanup.callback(typedb_client.close)
            app.state.annotation_entity_search = AnnotationEntitySearchTypeDb(
                typedb_client
            )
            app.state.annotation_publisher = AnnotationPublisherPostgres(
                pool, typedb_client
            )
            app.state.ingested_document_store = TypeDbIngestedDocumentStore(
                typedb_client
            )
            employee_directory = EmployeeDirectoryTypeDb(typedb_client, pool)
            employee_profiles = EmployeeProfilePublicationTypeDb(
                typedb_client, pool, employee_directory
            )
            workbook_graph = WorkbookGraphTypeDb(
                typedb_client, employee_directory, employee_profiles
            )
            employee_writer = EmployeeWriterTypeDb(pool, employee_profiles)
            app.state.employee_directory = employee_directory
            app.state.employee_profiles = employee_profiles
            app.state.workbook_graph = workbook_graph
            app.state.graph_client = client
            document_writer = DocumentWriterPostgres(pool)
            app.state.document_ingestion_store = document_writer
            app.state.postgres_pool = await cleanup.enter_async_context(pool)
            await document_writer.interrupt_ingestions()
            await employee_writer.interrupt_employee_sync_runs()
            await interrupt_ubwfris_imports(
                pool, workbook_graph, employee_writer.recover_publications
            )
            yield


app = FastAPI(title="HAN API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(employees_router)
app.include_router(operations_router)
app.include_router(documents_router)
app.include_router(standalone_annotations_router)
app.include_router(ubwfris_snapshots_router)
