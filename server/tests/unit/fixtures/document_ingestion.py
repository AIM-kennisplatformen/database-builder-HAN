from collections.abc import AsyncGenerator
from unittest.mock import MagicMock, create_autospec
from uuid import UUID

import pytest

from domain.models.documents.ingestion import (
    DocumentProcessingCandidate,
    DocumentProcessingState,
    ProcessingOutcome,
)
from domain.ports.documents.content_processor import ContentProcessor
from domain.ports.documents.group_drive_source import UserGroup
from domain.ports.documents.metadata_source import DocumentMetadataScan
from domain.ports.documents.source import DocumentSource
from domain.ports.documents.vector_store import (
    DocumentVectorStore,
    IngestedDocumentStore,
)
from domain.ports.documents.vectorizer import DocumentVectorizer
from domain.ports.documents.writer import (
    DocumentInventory,
    DocumentWriter,
    MetadataDriveIngestRun,
)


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


@pytest.fixture
def failed_candidate() -> DocumentProcessingCandidate:
    return DocumentProcessingCandidate(
        "drive-1",
        "item-1",
        "guide.docx",
        "general",
        "content-v1",
        DocumentProcessingState(
            active_content_version="content-v1",
            active_policy_version="policy-v1",
            last_attempt_content_version="content-v1",
            last_attempt_policy_version="policy-v1",
            last_outcome=ProcessingOutcome.FAILED,
        ),
    )


async def _groups(_user_id: str) -> AsyncGenerator[UserGroup]:
    yield UserGroup("group-1", "Group")
