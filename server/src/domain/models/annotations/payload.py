from collections.abc import Iterator
from dataclasses import dataclass, fields
from typing import Literal, cast
from uuid import UUID

type AnnotationEntityKind = Literal[
    "person", "contact_card", "project", "document", "topic", "organization"
]
type AnnotationReferenceSource = Literal["local", "graph"]


@dataclass(frozen=True, kw_only=True)
class AnnotationReference[EntityKind: str]:
    kind: EntityKind
    source: AnnotationReferenceSource
    id: str


@dataclass(frozen=True, kw_only=True)
class AnnotationMetadata:
    key: str
    value: str


@dataclass(frozen=True, kw_only=True)
class AnnotationEntityFields:
    source: AnnotationReferenceSource
    id: str


@dataclass(frozen=True, kw_only=True)
class AnnotationPerson(AnnotationEntityFields):
    kind: Literal["person"]
    default_entity_id: UUID | None = None
    given_name: str | None = None
    surname: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationContactCard(AnnotationEntityFields):
    kind: Literal["contact_card"]
    mail: str | None = None
    phone: str | None = None
    website: str | None = None


@dataclass(frozen=True, kw_only=True)
class AnnotationProject(AnnotationEntityFields):
    kind: Literal["project"]
    default_entity_id: UUID | None = None
    project_name: str | None = None
    project_id_manual: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationDocument(AnnotationEntityFields):
    kind: Literal["document"]
    title: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationTopic(AnnotationEntityFields):
    kind: Literal["topic"]
    topic_name: str | None = None
    metadata: tuple[AnnotationMetadata, ...] = ()


type AnnotationEntity = (
    AnnotationPerson
    | AnnotationContactCard
    | AnnotationProject
    | AnnotationDocument
    | AnnotationTopic
)


@dataclass(frozen=True, kw_only=True)
class AnnotationContactChannel:
    kind: Literal["contact_channel"]
    information: AnnotationReference[Literal["contact_card"]]
    contactable: AnnotationReference[Literal["person", "project", "organization"]]


@dataclass(frozen=True, kw_only=True)
class AnnotationEmployment:
    kind: Literal["employment"]
    employee: AnnotationReference[Literal["person"]]
    employer: AnnotationReference[Literal["organization"]]
    job_title: str | None = None


@dataclass(frozen=True, kw_only=True)
class AnnotationProjectStructure:
    kind: Literal["project_structure"]
    parent: AnnotationReference[Literal["project"]]
    child: AnnotationReference[Literal["project"]]


@dataclass(frozen=True, kw_only=True)
class AnnotationProjectMaterial:
    kind: Literal["project_material"]
    project: AnnotationReference[Literal["project"]]
    document: AnnotationReference[Literal["document"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationDocumentContribution:
    kind: Literal["document_contribution", "authoring"]
    document: AnnotationReference[Literal["document"]]
    person: AnnotationReference[Literal["person"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationProjectParticipation:
    kind: Literal["project_participation", "project_management"]
    project: AnnotationReference[Literal["project"]]
    person: AnnotationReference[Literal["person"]]
    metadata: tuple[AnnotationMetadata, ...] = ()


@dataclass(frozen=True, kw_only=True)
class AnnotationTopicAssignment:
    kind: Literal["topic_assignment", "competency", "interest", "responsibility"]
    topic: AnnotationReference[Literal["topic"]]
    subject: AnnotationReference[Literal["person", "project", "document"]]


type AnnotationRelation = (
    AnnotationContactChannel
    | AnnotationEmployment
    | AnnotationProjectStructure
    | AnnotationProjectMaterial
    | AnnotationDocumentContribution
    | AnnotationProjectParticipation
    | AnnotationTopicAssignment
)


@dataclass(frozen=True, kw_only=True)
class AnnotationPayload:
    entities: tuple[AnnotationEntity, ...] = ()
    relations: tuple[AnnotationRelation, ...] = ()

    def __post_init__(self) -> None:
        self.validate_entity_references()

    def validate_entity_references(self) -> None:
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
            for role, player in annotation_roles(relation):
                if (
                    player.source == "local"
                    and local_kinds_by_id.get(player.id) != player.kind
                ):
                    raise ValueError(
                        f"{relation.kind}.{role} must reference a local {player.kind} "
                        f"with ID {player.id!r}"
                    )


def annotation_roles(
    relation: AnnotationRelation,
) -> Iterator[tuple[str, AnnotationReference[AnnotationEntityKind]]]:
    for field in fields(relation):
        player = getattr(relation, field.name)
        if isinstance(player, AnnotationReference):
            yield field.name, cast(AnnotationReference[AnnotationEntityKind], player)
