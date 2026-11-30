from collections.abc import AsyncGenerator
from unittest.mock import MagicMock, create_autospec
from uuid import UUID

import pytest

from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.document_metadata_source import DocumentMetadataScan
from domain.ports.documents.document_source import DocumentSource
from domain.ports.documents.document_vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.document_vectorizer import DocumentVectorizer
from domain.ports.documents.document_writer import (
    DocumentInventory,
    DocumentWriter,
    MetadataDriveIngestRun,
)
from domain.ports.documents.group_drive_source import UserGroup


async def _groups(_user_id: str) -> AsyncGenerator[UserGroup]:
    yield UserGroup("group-1", "Group")


@pytest.fixture
def source() -> MagicMock:
    source = create_autospec(DocumentSource, instance=True, spec_set=True)
    source.stream_user_groups.side_effect = _groups
    source.get_content_version.return_value = "v1"
    source.scan_metadata.return_value = DocumentMetadataScan(
        (), (), "delta-next", False
    )
    return source


@pytest.fixture
def writer() -> MagicMock:
    writer = create_autospec(DocumentWriter, instance=True, spec_set=True)
    writer.begin_ingestion.return_value = UUID("4f7c22b0-2be7-4614-9b1e-228f82f4560f")
    writer.inventory = create_autospec(DocumentInventory, instance=True, spec_set=True)
    writer.inventory.begin_metadata_run.return_value = MetadataDriveIngestRun(
        UUID(int=1), None, False
    )
    return writer


@pytest.fixture
def processor() -> MagicMock:
    return create_autospec(ContentProcessor, instance=True, spec_set=True)


@pytest.fixture
def vectorizer() -> MagicMock:
    return create_autospec(DocumentVectorizer, instance=True, spec_set=True)


@pytest.fixture
def vector_store() -> MagicMock:
    return create_autospec(DocumentVectorStore, instance=True, spec_set=True)


@pytest.fixture
def ingested_store() -> MagicMock:
    writer = create_autospec(IngestedDocumentStore, instance=True, spec_set=True)
    writer.get_active_generation.return_value = None
    return writer
