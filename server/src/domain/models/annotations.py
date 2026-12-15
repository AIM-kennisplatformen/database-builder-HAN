from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

type AnnotationId = Annotated[str, StringConstraints(min_length=1)]
type AnnotationEntityKind = Literal[
    "person", "contact_card", "project", "document", "topic", "organization"
]
type AnnotationReferenceSource = Literal["local", "graph"]


class AnnotationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AnnotationReference[EntityKind: str](AnnotationModel):
    kind: EntityKind
    source: AnnotationReferenceSource
    id: AnnotationId


class AnnotationMetadata(AnnotationModel):
    key: str
    value: str


class AnnotationEntityFields(AnnotationModel):
    source: AnnotationReferenceSource
    id: AnnotationId


class AnnotationPerson(AnnotationEntityFields):
    kind: Literal["person"]
    default_entity_id: UUID | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    given_name: str | None = None
    surname: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationContactCard(AnnotationEntityFields):
    kind: Literal["contact_card"]
    mail: str | None = None
    phone: str | None = None
    website: str | None = None


class AnnotationProject(AnnotationEntityFields):
    kind: Literal["project"]
    default_entity_id: UUID | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    project_name: str | None = None
    project_id_manual: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationDocument(AnnotationEntityFields):
    kind: Literal["document"]
    title: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationTopic(AnnotationEntityFields):
    kind: Literal["topic"]
    topic_name: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


type AnnotationEntity = Annotated[
    AnnotationPerson
    | AnnotationContactCard
    | AnnotationProject
    | AnnotationDocument
    | AnnotationTopic,
    Field(discriminator="kind"),
]


class AnnotationContactChannel(AnnotationModel):
    kind: Literal["contact_channel"]
    information: AnnotationReference[Literal["contact_card"]]
    contactable: AnnotationReference[Literal["person", "project", "organization"]]


class AnnotationEmployment(AnnotationModel):
    kind: Literal["employment"]
    employee: AnnotationReference[Literal["person"]]
    employer: AnnotationReference[Literal["organization"]]
    job_title: str | None = None


class AnnotationProjectStructure(AnnotationModel):
    kind: Literal["project_structure"]
    parent: AnnotationReference[Literal["project"]]
    child: AnnotationReference[Literal["project"]]


class AnnotationProjectMaterial(AnnotationModel):
    kind: Literal["project_material"]
    project: AnnotationReference[Literal["project"]]
    document: AnnotationReference[Literal["document"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationDocumentContribution(AnnotationModel):
    kind: Literal["document_contribution", "authoring"]
    document: AnnotationReference[Literal["document"]]
    person: AnnotationReference[Literal["person"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationProjectParticipation(AnnotationModel):
    kind: Literal["project_participation", "project_management"]
    project: AnnotationReference[Literal["project"]]
    person: AnnotationReference[Literal["person"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


class AnnotationTopicAssignment(AnnotationModel):
    kind: Literal["topic_assignment", "competency", "interest", "responsibility"]
    topic: AnnotationReference[Literal["topic"]]
    subject: AnnotationReference[Literal["person", "project", "document"]]


type AnnotationRelation = Annotated[
    AnnotationContactChannel
    | AnnotationEmployment
    | AnnotationProjectStructure
    | AnnotationProjectMaterial
    | AnnotationDocumentContribution
    | AnnotationProjectParticipation
    | AnnotationTopicAssignment,
    Field(discriminator="kind"),
]


class AnnotationPayload(AnnotationModel):
    entities: tuple[AnnotationEntity, ...] = ()
    relations: tuple[AnnotationRelation, ...] = ()

    @model_validator(mode="after")
    def validate_entity_references(self) -> Self:
        entity_ids: set[tuple[AnnotationReferenceSource, str, str]] = set()
        local_kinds_by_id: dict[str, AnnotationEntityKind] = {}
        for entity in self.entities:
            entity_key = (entity.source, entity.kind, entity.id)
            if entity_key in entity_ids:
                raise ValueError(
                    f"Duplicate annotation entity {entity.kind} {entity.id!r}"
                )
            entity_ids.add(entity_key)
            if entity.source == "local":
                if entity.id in local_kinds_by_id:
                    raise ValueError(f"Duplicate local annotation ID {entity.id!r}")
                local_kinds_by_id[entity.id] = entity.kind

        for relation in self.relations:
            for role, player in relation:
                if (
                    isinstance(player, AnnotationReference)
                    and player.source == "local"
                    and local_kinds_by_id.get(player.id) != player.kind
                ):
                    raise ValueError(
                        f"{relation.kind}.{role} must reference a local {player.kind} "
                        f"with ID {player.id!r}"
                    )
        return self
