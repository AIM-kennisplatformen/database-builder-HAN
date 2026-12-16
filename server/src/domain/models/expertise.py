"""Call configuration and graph evidence for expertise discovery."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

type ExpertiseNodeKind = Literal["topic", "document", "project", "person"]


class TopicRelationship(StrEnum):
    TOPIC_ASSIGNMENT = "topic_assignment"
    COMPETENCY = "competency"
    INTEREST = "interest"
    RESPONSIBILITY = "responsibility"


class ExpertiseHop(StrEnum):
    TOPIC_DOCUMENT = "topic_document"
    TOPIC_PROJECT = "topic_project"
    DOCUMENT_PERSON = "document_person"
    PROJECT_PERSON = "project_person"
    DOCUMENT_PROJECT = "document_project"
    PROJECT_DOCUMENT = "project_document"
    PROJECT_PROJECT = "project_project"


DIRECT_WEIGHTS: dict[TopicRelationship, float] = {
    TopicRelationship.TOPIC_ASSIGNMENT: 0.8,
    TopicRelationship.COMPETENCY: 1.0,
    TopicRelationship.INTEREST: 0.6,
    TopicRelationship.RESPONSIBILITY: 0.8,
}

# Each hop lists the exact TypeDB relation types accepted for those endpoints.
# The two directions of project_structure use separate relationship names.
TRANSITIVE_WEIGHTS: dict[ExpertiseHop, dict[str, float]] = {
    ExpertiseHop.TOPIC_DOCUMENT: {
        relationship: weight * 0.95 for relationship, weight in DIRECT_WEIGHTS.items()
    },
    ExpertiseHop.TOPIC_PROJECT: {
        relationship: weight * 0.75 for relationship, weight in DIRECT_WEIGHTS.items()
    },
    ExpertiseHop.DOCUMENT_PERSON: {"authoring": 1.0, "document_contribution": 0.8},
    ExpertiseHop.PROJECT_PERSON: {
        "project_management": 1.0,
        "project_participation": 0.8,
    },
    ExpertiseHop.DOCUMENT_PROJECT: {"project_material": 0.8},
    ExpertiseHop.PROJECT_DOCUMENT: {"project_material": 0.8},
    ExpertiseHop.PROJECT_PROJECT: {"project_parent": 0.7, "project_child": 0.7},
}


@dataclass(frozen=True, kw_only=True)
class ExpertiseWeights:
    direct: dict[TopicRelationship, float] = field(default_factory=dict)
    transitive: dict[ExpertiseHop, dict[str, float]] = field(default_factory=dict)
    hop_decay: float = 0.6

    def __post_init__(self) -> None:
        for hop, overrides in self.transitive.items():
            invalid = overrides.keys() - TRANSITIVE_WEIGHTS[hop].keys()
            if invalid:
                supported = ", ".join(sorted(TRANSITIVE_WEIGHTS[hop]))
                raise ValueError(
                    f"Unsupported relationships for {hop}: {', '.join(sorted(invalid))}. "
                    f"Supported relationships: {supported}."
                )
        weights = (
            self.hop_decay,
            *self.direct.values(),
            *(
                weight
                for overrides in self.transitive.values()
                for weight in overrides.values()
            ),
        )
        if any(isinstance(weight, bool) or not 0 <= weight <= 1 for weight in weights):
            raise ValueError("Expertise weights must be between 0 and 1")


@dataclass(frozen=True, kw_only=True)
class ExpertiseNode:
    kind: ExpertiseNodeKind
    id: str


@dataclass(frozen=True, kw_only=True)
class ExpertiseLink:
    """A directed step from the searched topic toward potential experts."""

    source: ExpertiseNode
    relationship: str
    target: ExpertiseNode

    @property
    def hop(self) -> ExpertiseHop | None:
        if self.source.kind == "topic" and self.target.kind == "person":
            return None
        return ExpertiseHop(f"{self.source.kind}_{self.target.kind}")

    def __post_init__(self) -> None:
        hop = self.hop
        supported = DIRECT_WEIGHTS if hop is None else TRANSITIVE_WEIGHTS[hop]
        if self.relationship not in supported:
            raise ValueError(
                f"Relationship {self.relationship!r} cannot connect "
                f"{self.source.kind} to {self.target.kind}."
            )


@dataclass(frozen=True, kw_only=True)
class RankedExpertiseMatch:
    person: ExpertiseNode
    score: float
    path: tuple[ExpertiseLink, ...]
