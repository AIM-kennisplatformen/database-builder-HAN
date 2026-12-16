"""Reader authorization failures for expertise search."""

from domain.exceptions.error import DomainError


class ExpertiseReaderMismatch(DomainError):
    """The delegated Microsoft Graph reader differs from the signed-in user."""
