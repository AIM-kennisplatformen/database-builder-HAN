"""Failures raised while selecting documents for ingestion."""

from domain.exceptions.error import OperationFailure
from domain.models.documents.document_ingestion import DocumentIngestionFailureSummary


class DocumentCandidateSelectionFailure(OperationFailure):
    def __init__(self) -> None:
        super().__init__(
            "document_ingest.selection_failed",
            DocumentIngestionFailureSummary("document_ingest.selection"),
        )
