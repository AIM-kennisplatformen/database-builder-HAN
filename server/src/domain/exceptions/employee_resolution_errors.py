"""Failures resolving workbook names against the employee source."""

from domain.exceptions.error import DomainError


class EmployeeLookupUnavailable(DomainError):
    """Microsoft Graph could not complete a name lookup and the import can retry."""
