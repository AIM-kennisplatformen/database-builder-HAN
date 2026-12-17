"""Discover candidate expertise relationships in TypeDB before checking their sources."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import batched
from typing import cast

from typedb.driver import Transaction

from domain.models.annotations.publication import (
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationGraphRelation,
    AnnotationGraphRole,
    GraphRelationKind,
)
from domain.models.expertise import ExpertiseLink, ExpertiseNode, ExpertiseNodeKind
from domain.ports.expertise.search import ExpertiseSearchRequest
from infrastructure.annotations.publication.intent import build_annotation_fact_id
from infrastructure.shared.typedb.query import rows

_ENTITY_KEYS = {
    "topic": "topic_name",
    "person": "person_id",
    "project": "project_id",
    "document": "document_id",
}

WORKBOOK_RELATIONSHIPS = ("project_structure", "project_management")
PROFILE_RELATIONSHIPS = ("competency", "interest", "responsibility")


@dataclass(frozen=True)
class ExpertiseCandidate:
    link: ExpertiseLink
    annotation_fact_id: str
    provenance: tuple[str, str] | None


@dataclass(frozen=True)
class _EdgePattern:
    relation: GraphRelationKind
    source_role: str
    target_role: str
    target_kind: ExpertiseNodeKind
    relationship: str | None = None


_EDGE_PATTERNS: dict[ExpertiseNodeKind, tuple[_EdgePattern, ...]] = {
    "topic": (
        _EdgePattern("topic_assignment", "topic", "subject", "person"),
        _EdgePattern("topic_assignment", "topic", "subject", "project"),
        _EdgePattern("topic_assignment", "topic", "subject", "document"),
    ),
    "project": (
        _EdgePattern("project_material", "project", "document", "document"),
        _EdgePattern("project_management", "project", "person", "person"),
        _EdgePattern("project_participation", "project", "person", "person"),
        _EdgePattern(
            "project_structure", "parent", "child", "project", "project_child"
        ),
        _EdgePattern(
            "project_structure", "child", "parent", "project", "project_parent"
        ),
    ),
    "document": (
        _EdgePattern("project_material", "document", "project", "project"),
        _EdgePattern("authoring", "document", "person", "person"),
        _EdgePattern("document_contribution", "document", "person", "person"),
    ),
}


def _read_edges(
    transaction: Transaction,
    source_kind: ExpertiseNodeKind,
    source_ids: set[str],
    pattern: _EdgePattern,
) -> set[ExpertiseCandidate]:
    relation_match = "isa" if source_kind == "topic" else "isa!"
    has_provenance = (
        source_kind == "topic" or pattern.relation in WORKBOOK_RELATIONSHIPS
    )
    provenance_match = (
        "try { $edge has provenance_id $provenance; };" if has_provenance else ""
    )
    provenance_select = ", $provenance" if has_provenance else ""
    query = f"""given $source_id: string;
        match $source isa {source_kind}, has {_ENTITY_KEYS[source_kind]} == $source_id;
        $target isa {pattern.target_kind}, has {_ENTITY_KEYS[pattern.target_kind]} $target_id;
        $edge {relation_match} {pattern.relation},
            links ({pattern.source_role}: $source, {pattern.target_role}: $target);
        {provenance_match}
        select $source_id, $target_id, $edge{provenance_select};"""

    candidates: set[ExpertiseCandidate] = set()
    for batch in batched(sorted(source_ids), 200):
        for row in rows(transaction, query, [{"source_id": key} for key in batch]):
            source, target, edge = (
                row.get("source_id"),
                row.get("target_id"),
                row.get("edge"),
            )
            if source is None or target is None or edge is None:
                continue
            source_id = source.as_value().get_string()
            target_id = target.as_attribute().get_string()
            kind = cast(GraphRelationKind, edge.as_relation().get_type().get_label())
            players = {
                pattern.source_role: AnnotationGraphEntity(
                    kind=source_kind, id=source_id
                ),
                pattern.target_role: AnnotationGraphEntity(
                    kind=pattern.target_kind, id=target_id
                ),
            }
            annotation = AnnotationGraphFact(
                target=AnnotationGraphRelation(
                    kind=kind,
                    roles=tuple(
                        AnnotationGraphRole(name=role, player=player)
                        for role, player in sorted(players.items())
                    ),
                )
            )
            provenance = row.get("provenance") if has_provenance else None
            candidates.add(
                ExpertiseCandidate(
                    link=ExpertiseLink(
                        source=ExpertiseNode(kind=source_kind, id=source_id),
                        relationship=pattern.relationship or kind,
                        target=ExpertiseNode(kind=pattern.target_kind, id=target_id),
                    ),
                    annotation_fact_id=build_annotation_fact_id(annotation),
                    provenance=(kind, provenance.as_attribute().get_string())
                    if provenance is not None
                    else None,
                )
            )
    return candidates


def _read_matching_topic_names(transaction: Transaction, topic: str) -> set[str]:
    query = """given $topic: string;
        match $source isa topic, has topic_name $name;
        $name contains $topic;
        select $name;"""
    folded_topic = topic.casefold()
    matches: set[str] = set()
    for row in rows(transaction, query, [{"topic": topic}]):
        value = row.get("name")
        if value is None:
            continue
        name = value.as_attribute().get_string()
        if name.casefold() == folded_topic:
            matches.add(name)
    return matches


def read_expertise_candidates(
    transaction: Transaction, request: ExpertiseSearchRequest
) -> set[ExpertiseCandidate]:
    topic_names = _read_matching_topic_names(transaction, request.topic)
    if not topic_names:
        return set()
    frontier: dict[ExpertiseNodeKind, set[str]] = {"topic": topic_names}
    visited = {ExpertiseNode(kind="topic", id=name) for name in topic_names}
    candidates: set[ExpertiseCandidate] = set()
    for depth in range(request.max_hops):
        next_frontier: dict[ExpertiseNodeKind, set[str]] = defaultdict(set)
        for source_kind, source_ids in frontier.items():
            for pattern in _EDGE_PATTERNS[source_kind]:
                if pattern.target_kind != "person" and depth + 1 == request.max_hops:
                    continue
                edges = _read_edges(transaction, source_kind, source_ids, pattern)
                candidates.update(edges)
                for edge in edges:
                    target = edge.link.target
                    if target.kind != "person" and target not in visited:
                        visited.add(target)
                        next_frontier[target.kind].add(target.id)
        if not next_frontier:
            break
        frontier = next_frontier
    if not any(edge.link.target.kind == "person" for edge in candidates):
        return set()
    return candidates
