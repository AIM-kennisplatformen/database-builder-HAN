"""Rank expertise using relationships already authorized for the current reader."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from domain.models.expertise import (
    DIRECT_WEIGHTS,
    TRANSITIVE_WEIGHTS,
    ExpertiseLink,
    ExpertiseNode,
    ExpertiseNodeKind,
    RankedExpertiseMatch,
    TopicRelationship,
)
from domain.ports.expertise.search import ExpertiseSearchRequest

type NodeKey = tuple[ExpertiseNodeKind, str]


@dataclass(frozen=True)
class _ScoredPath:
    score: float
    links: tuple[ExpertiseLink, ...] = ()

    def sort_key(self) -> tuple[float, int, tuple[tuple[str, NodeKey, str], ...]]:
        return (
            -self.score,
            len(self.links),
            tuple(
                (link.relationship, _node_key(link.target), link.source.id)
                for link in self.links
            ),
        )


def _node_key(node: ExpertiseNode) -> NodeKey:
    return node.kind, node.id.casefold() if node.kind == "topic" else node.id


def _relationship_weight(link: ExpertiseLink, request: ExpertiseSearchRequest) -> float:
    hop = link.hop
    if hop is None:
        relationship = TopicRelationship(link.relationship)
        return request.weights.direct.get(relationship, DIRECT_WEIGHTS[relationship])
    default = TRANSITIVE_WEIGHTS[hop][link.relationship]
    return request.weights.transitive.get(hop, {}).get(link.relationship, default)


def find_experts(
    request: ExpertiseSearchRequest, authorized_links: Iterable[ExpertiseLink]
) -> list[RankedExpertiseMatch]:
    """Return each person's strongest path from the case-insensitive topic name.

    The caller must authorize every node, relationship, and source fact before
    supplying it here. People terminate paths. A topic can reach a person
    directly or through documents and projects.
    """
    outgoing: dict[NodeKey, list[tuple[ExpertiseLink, float]]] = defaultdict(list)
    for link in authorized_links:
        weight = _relationship_weight(link, request)
        if weight:
            outgoing[_node_key(link.source)].append((link, weight))

    people: dict[NodeKey, _ScoredPath] = {}
    frontier: dict[NodeKey, _ScoredPath] = {
        ("topic", request.topic.casefold()): _ScoredPath(1)
    }
    for depth in range(request.max_hops):
        next_frontier: dict[NodeKey, _ScoredPath] = {}
        decay = request.weights.hop_decay if depth else 1
        if not frontier or not decay:
            break
        # Keeping the best prefix per node and depth avoids enumerating paths.
        # Every later factor is at most one, so cycles cannot improve the score.
        for node, prefix in frontier.items():
            for link, weight in outgoing.get(node, ()):
                target = _node_key(link.target)
                path = _ScoredPath(prefix.score * weight * decay, (*prefix.links, link))
                candidates = people if link.target.kind == "person" else next_frontier
                previous = candidates.get(target)
                if previous is None or path.sort_key() < previous.sort_key():
                    candidates[target] = path
        frontier = next_frontier

    ranked = sorted(
        people.items(),
        key=lambda entry: (-entry[1].score, len(entry[1].links), entry[0]),
    )
    return [
        RankedExpertiseMatch(
            person=path.links[-1].target, score=path.score, path=path.links
        )
        for _, path in ranked[: request.limit]
    ]
