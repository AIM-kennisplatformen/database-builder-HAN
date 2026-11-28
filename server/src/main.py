from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from azure.identity import InteractiveBrowserCredential
from fastapi.applications import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from msgraph.graph_service_client import GraphServiceClient
from psycopg.connection_async import AsyncConnection
from psycopg.conninfo import make_conninfo
from psycopg.rows import TupleRow
from psycopg_pool.pool_async import AsyncConnectionPool

from api.routes.documents.router import router as documents_router
from api.routes.employees.router import router as employees_router
from api.routes.operations import router as operations_router
from api.routes.ubwfris.snapshots.router import router as ubwfris_snapshots_router
from config import config
from infrastructure.docling.processor import DoclingContentProcessor
from infrastructure.embeddings.nebius import NebiusDocumentVectorizer
from infrastructure.msgraph.document_content_source import (
    DocumentContentSourceMsGraph,
)
from infrastructure.msgraph.document_metadata.source import (
    DocumentMetadataSourceSharePoint,
)
from infrastructure.msgraph.employee_source import (
    EmployeeSourceMsGraph,
)
from infrastructure.msgraph.group_drive_source import GroupDriveSourceMsGraph
from infrastructure.postgres.document_store import DocumentStorePostgres
from infrastructure.postgres.employee_writer import EmployeeWriterPostgres
from infrastructure.postgres.ubwfris_writer import interrupt_ubwfris_snapshots
from infrastructure.qdrant.document_vector_store import QdrantDocumentVectorStore
from infrastructure.typedb.ingested_document_store import (
    TypeDbIngestedDocumentStore,
)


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
async def lifespan(app: FastAPI):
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

        document_content_source = None
        document_vectorizer = None
        document_vector_store = None
        ingested_document_store = None
        try:
            app.state.employee_source = EmployeeSourceMsGraph(
                client, config.graph.employee_group.id
            )
            app.state.document_metadata_source = DocumentMetadataSourceSharePoint(
                client
            )
            document_content_source = DocumentContentSourceMsGraph(client)
            app.state.document_content_source = document_content_source
            app.state.docling_content_processor = DoclingContentProcessor()
            document_vectorizer = NebiusDocumentVectorizer()
            app.state.document_vectorizer = document_vectorizer
            document_vector_store = QdrantDocumentVectorStore()
            app.state.document_vector_store = document_vector_store
            ingested_document_store = TypeDbIngestedDocumentStore()
            app.state.ingested_document_store = ingested_document_store
            app.state.group_drive_source = GroupDriveSourceMsGraph(client)
            app.state.graph_client = client
            app.state.document_ingestion_store = DocumentStorePostgres(pool)
            async with pool:
                app.state.postgres_pool = pool
                await DocumentStorePostgres(pool).interrupt_metadata_runs()
                await DocumentStorePostgres(pool).interrupt_document_ingestions()
                await EmployeeWriterPostgres(pool).interrupt_employee_sync_runs()
                await interrupt_ubwfris_snapshots(pool)
                yield
        finally:
            try:
                if document_content_source is not None:
                    await document_content_source.aclose()
            finally:
                try:
                    if document_vectorizer is not None:
                        await document_vectorizer.aclose()
                finally:
                    try:
                        if document_vector_store is not None:
                            await document_vector_store.aclose()
                    finally:
                        if ingested_document_store is not None:
                            ingested_document_store.close()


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
app.include_router(ubwfris_snapshots_router)
