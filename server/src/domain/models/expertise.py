"""Call configuration and graph evidence for expertise discovery."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

type ExpertiseNodeKind = Literal["topic", "document", "project", "person"]
type ExpertiseWeight = Annotated[float, Field(ge=0, le=1, strict=True)]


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


class ExpertiseWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direct: dict[TopicRelationship, ExpertiseWeight] = Field(
        default_factory=dict,
        description="Overrides for one-hop topic-to-person relationships. Zero disables a relationship.",
    )
    transitive: dict[ExpertiseHop, dict[str, ExpertiseWeight]] = Field(
        default_factory=dict,
        description=(
            "Overrides by hop and exact relationship, for example "
            '{"topic_document": {"topic_assignment": 0.95}, '
            '"topic_project": {"topic_assignment": 0.65}}. '
            "Zero disables a relationship for that hop. Supported relationships:\n"
            + "\n".join(
                f"{hop}: {', '.join(relationships)}"
                for hop, relationships in TRANSITIVE_WEIGHTS.items()
            )
        ),
    )
    hop_decay: ExpertiseWeight = Field(
        default=0.6, description="Multiplier for every hop after the first."
    )

    @model_validator(mode="after")
    def validate_transitive_relationships(self) -> ExpertiseWeights:
        for hop, overrides in self.transitive.items():
            invalid = overrides.keys() - TRANSITIVE_WEIGHTS[hop].keys()
            if invalid:
                supported = ", ".join(sorted(TRANSITIVE_WEIGHTS[hop]))
                raise ValueError(
                    f"Unsupported relationships for {hop}: {', '.join(sorted(invalid))}. "
                    f"Supported relationships: {supported}."
                )
        return self


class ExpertiseSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    topic: str = Field(min_length=1, description="Exact HAN topic name.")
    weights: ExpertiseWeights = Field(default_factory=ExpertiseWeights)
    max_hops: int = Field(
        default=3, ge=1, le=8, strict=True, description="Use 1 for direct matches only."
    )
    limit: int = Field(
        default=10, ge=1, le=50, strict=True, description="Maximum number of people."
    )


class ExpertiseNode(BaseModel):
    kind: ExpertiseNodeKind
    id: str
    label: str


class ExpertiseLink(BaseModel):
    """A directed step from the searched topic toward potential experts."""

    source: ExpertiseNode
    relationship: str
    target: ExpertiseNode

    @property
    def hop(self) -> ExpertiseHop | None:
        if self.source.kind == "topic" and self.target.kind == "person":
            return None
        return ExpertiseHop(f"{self.source.kind}_{self.target.kind}")

    @model_validator(mode="after")
    def validate_relationship(self) -> ExpertiseLink:
        hop = self.hop
        supported = DIRECT_WEIGHTS if hop is None else TRANSITIVE_WEIGHTS[hop]
        if self.relationship not in supported:
            raise ValueError(
                f"Relationship {self.relationship!r} cannot connect "
                f"{self.source.kind} to {self.target.kind}."
            )
        return self


class ExpertiseMatch(BaseModel):
    person: ExpertiseNode
    score: float
    path: tuple[ExpertiseLink, ...]


class ExpertiseSearchResult(BaseModel):
    topic: str
    matches: list[ExpertiseMatch]
    document_coverage: Literal["complete", "partial"] | None = None
