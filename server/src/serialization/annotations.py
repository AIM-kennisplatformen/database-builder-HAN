from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    TypeAdapter,
    ValidateAs,
)

from domain.models.annotations import payload as domain
from domain.models.annotations.document_defaults import DocumentDefaultsPayload
from domain.models.annotations.publication import (
    AnnotationGraphFact,
    AnnotationGraphRelation,
)

type AnnotationId = Annotated[str, StringConstraints(min_length=1)]
type AnnotationEntityKind = Literal[
    "person", "contact_card", "project", "document", "topic", "organization"
]
type AnnotationReferenceSource = Literal["local", "graph"]


class AnnotationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)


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


# The wire models check field types and preserve the JSON shape. The domain
# constructors validate relationships between the resulting annotation values.
_domain_payload = TypeAdapter(domain.AnnotationPayload)
_domain_defaults = TypeAdapter(DocumentDefaultsPayload)


def _to_payload(wire: AnnotationPayload) -> domain.AnnotationPayload:
    return _domain_payload.validate_python(wire.model_dump())


def _to_defaults(wire: AnnotationPayload) -> DocumentDefaultsPayload:
    return _domain_defaults.validate_python(wire.model_dump())


def _to_wire(payload: domain.AnnotationPayload) -> AnnotationPayload:
    return AnnotationPayload.model_validate(payload)


type AnnotationPayloadValue = Annotated[
    domain.AnnotationPayload,
    ValidateAs(AnnotationPayload, _to_payload),
    PlainSerializer(_to_wire, return_type=AnnotationPayload),
]
type DocumentDefaultsPayloadValue = Annotated[
    DocumentDefaultsPayload,
    ValidateAs(AnnotationPayload, _to_defaults),
    PlainSerializer(_to_wire, return_type=AnnotationPayload),
]

annotation_payload_adapter = TypeAdapter(AnnotationPayloadValue)
document_defaults_adapter = TypeAdapter(DocumentDefaultsPayloadValue)
annotation_graph_fact_adapter = TypeAdapter(AnnotationGraphFact)
annotation_graph_relation_adapter = TypeAdapter(AnnotationGraphRelation)
