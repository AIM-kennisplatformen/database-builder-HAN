"""Failures raised while processing documents for ingestion."""

from collections.abc import Mapping


class EmbeddingRequestFailure(Exception):
    """An embedding HTTP failure with sanitized request diagnostics."""

    def __init__(
        self,
        status_code: int,
        attempt_count: int,
        rate_limit_headers: dict[str, str],
        detail: str | None = None,
    ) -> None:
        self.status_code: int = status_code
        self.attempt_count: int = attempt_count
        self.rate_limit_headers: dict[str, str] = rate_limit_headers
        super().__init__(detail or f"Embedding request returned HTTP {status_code}")


class QdrantUploadFailure(Exception):
    """A Qdrant point batch failure with safe upload diagnostics."""

    def __init__(
        self,
        *,
        total_point_count: int,
        failed_batch_index: int,
        failed_batch_point_count: int,
        completed_batch_count: int,
        cause: Exception,
        http_status: int | None = None,
    ) -> None:
        self.diagnostics: dict[str, object] = {
            "total_point_count": total_point_count,
            "failed_batch_index": failed_batch_index,
            "failed_batch_point_count": failed_batch_point_count,
            "completed_batch_count": completed_batch_count,
            "exception_type": type(cause).__name__,
        }
        if http_status is not None:
            self.diagnostics["http_status"] = http_status
        super().__init__(f"Qdrant point upload failed ({type(cause).__name__})")


class DocumentStageFailure(Exception):
    """Keep the failing per-document stage with the original cause."""

    def __init__(
        self,
        stage: str,
        cause: Exception,
        *,
        vectorization: Mapping[str, object] | None = None,
        vector_store: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(str(cause).strip() or type(cause).__name__)
        self.stage: str = stage
        self.cause: Exception = cause
        self.vectorization: Mapping[str, object] | None = vectorization
        self.vector_store: Mapping[str, object] | None = vector_store


class DocumentDiscoveryFailure(Exception):
    """Retain the drive responsible for a document discovery failure."""

    def __init__(self, drive_id: str, cause: Exception) -> None:
        super().__init__(str(cause))
        self.drive_id: str = drive_id
        self.cause: Exception = cause
