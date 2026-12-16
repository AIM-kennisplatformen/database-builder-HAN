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

from api.routing import router as api_router
from config import config
from domain.ports.expertise.search import ExpertiseSearch
from infrastructure.annotations.entity_search import AnnotationEntitySearchTypeDb
from infrastructure.annotations.publication.publisher import AnnotationPublisherPostgres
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
from infrastructure.employees.store.writer import EmployeeWriterTypeDb
from infrastructure.expertise.typedb import ExpertiseSearchTypeDb
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.ubwfris.store.typedb import interrupt_ubwfris_imports
from infrastructure.ubwfris.store.workbook_graph import WorkbookGraphTypeDb
from src.mcp.server import mcp_app
from state import ApplicationState, use_application_state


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
async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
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
            employee_source = EmployeeSourceMsGraph(
                client,
                employee_group.id,
                profile_batch_size=employee_group.profile_batch_size,
                profile_retries=employee_group.profile_retries,
                profile_batch_interval_seconds=employee_group.profile_batch_interval_seconds,
            )
            document_source = DocumentSourceMsGraph(client)
            _ = cleanup.push_async_callback(document_source.aclose)
            docling_content_processor = DoclingContentProcessor()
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
            qdrant_base = QdrantBase()
            _ = cleanup.push_async_callback(qdrant_base.aclose)
            typedb_client = TypeDbClient()
            _ = cleanup.callback(typedb_client.close)
            employee_directory = EmployeeDirectoryTypeDb(typedb_client, pool)
            employee_profiles = EmployeeProfilePublicationTypeDb(
                typedb_client, pool, employee_directory
            )
            workbook_graph = WorkbookGraphTypeDb(
                typedb_client, employee_directory, employee_profiles
            )
            employee_writer = EmployeeWriterTypeDb(pool, employee_profiles)
            document_writer = DocumentWriterPostgres(pool)
            _ = await cleanup.enter_async_context(pool)
            expertise_search: ExpertiseSearch | None = None
            if (
                config.studio_auth.service_key is not None
                and config.studio_auth.encryption_key is not None
            ):
                reader = await cleanup.enter_async_context(graph_client())
                expertise_search = ExpertiseSearchTypeDb(typedb_client, pool, reader)
            await document_writer.interrupt_ingestions()
            await employee_writer.interrupt_employee_sync_runs()
            await interrupt_ubwfris_imports(
                pool, workbook_graph, employee_writer.recover_publications
            )
            cleanup.enter_context(
                use_application_state(
                    ApplicationState(
                        employee_source=employee_source,
                        graph_client=client,
                        postgres_pool=pool,
                        document_source=document_source,
                        docling_content_processor=docling_content_processor,
                        document_vectorizer=document_vectorizer,
                        document_vector_store=QdrantDocumentVectorStore(qdrant_base),
                        ingested_document_store=TypeDbIngestedDocumentStore(
                            typedb_client
                        ),
                        document_ingestion_store=document_writer,
                        employee_directory=employee_directory,
                        employee_profiles=employee_profiles,
                        workbook_graph=workbook_graph,
                        annotation_entity_search=AnnotationEntitySearchTypeDb(
                            typedb_client
                        ),
                        annotation_publisher=AnnotationPublisherPostgres(
                            pool, typedb_client
                        ),
                        expertise_search=expertise_search,
                    )
                )
            )
            _ = await cleanup.enter_async_context(mcp_app.lifespan(mcp_app))
            yield


app = FastAPI(title="HAN API", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)
app.mount("/mcp", mcp_app)
