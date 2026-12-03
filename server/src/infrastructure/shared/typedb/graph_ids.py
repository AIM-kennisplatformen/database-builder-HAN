"""Derive stable identifiers for graph facts from their natural identity."""

from json import dumps
from uuid import UUID, uuid5

GRAPH_ID_NAMESPACE = UUID("d23884e8-17a0-5ef5-90d9-95d5649e9d45")


def stable_graph_id(kind: str, *parts: str | int) -> str:
    identity = dumps([kind, *parts], ensure_ascii=False, separators=(",", ":"))
    return str(uuid5(GRAPH_ID_NAMESPACE, identity))
