"""Serialize persisted domain records for PostgreSQL JSON columns."""

from dataclasses import fields
from typing import cast

from domain.models.base import PersistedRecord


def record_to_json(record: PersistedRecord) -> dict[str, object]:
    """Convert a persisted dataclass to the JSON object stored in Postgres."""
    payload: dict[str, object] = {}
    for field in fields(record):
        value = cast(object, getattr(record, field.name))
        if value is None and field.name in record.omit_none_fields:
            continue
        if isinstance(value, tuple):
            value = list(cast(tuple[object, ...], value))
        payload[field.name] = value
    return payload
