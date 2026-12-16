"""Validation and schema for configurable expertise weights over MCP."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from domain.models.expertise import (
    TRANSITIVE_WEIGHTS,
    ExpertiseHop,
    ExpertiseWeights,
    TopicRelationship,
)

type ExpertiseWeight = Annotated[float, Field(ge=0, le=1, strict=True)]


class ExpertiseWeightsInput(BaseModel):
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
    def validate_transitive_relationships(self) -> Self:
        self.to_domain()
        return self

    def to_domain(self) -> ExpertiseWeights:
        return ExpertiseWeights(
            direct=self.direct,
            transitive=self.transitive,
            hop_decay=self.hop_decay,
        )
