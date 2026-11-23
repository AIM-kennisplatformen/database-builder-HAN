from domain.models.base import PersistedRecord


class DomainError(Exception):
    """Base class for domain errors."""

    failure_summary: PersistedRecord | None = None


class OperationFailure(DomainError):
    """An operation failure with a public-safe durable status and summary."""

    failure_code: str
    failure_summary: PersistedRecord | None

    def __init__(self, failure_code: str, failure_summary: PersistedRecord) -> None:
        super().__init__(failure_code)
        self.failure_code = failure_code
        self.failure_summary = failure_summary
