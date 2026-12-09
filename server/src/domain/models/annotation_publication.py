from typing import Literal

from domain.models.annotations import AnnotationModel

type GraphEntityKind = Literal[
    "person", "project", "document", "topic", "organization", "contact_card"
]
type GraphRelationKind = Literal[
    "contact_channel",
    "employment",
    "project_structure",
    "project_material",
    "document_contribution",
    "authoring",
    "project_participation",
    "project_management",
    "topic_assignment",
    "competency",
    "interest",
    "responsibility",
]
type GraphAttribute = Literal[
    "given_name",
    "surname",
    "project_name",
    "title",
    "mail",
    "phone",
    "website",
    "job_title",
]


class AnnotationGraphEntity(AnnotationModel):
    kind: GraphEntityKind
    id: str


class AnnotationGraphRole(AnnotationModel):
    name: str
    player: AnnotationGraphEntity


class AnnotationGraphRelation(AnnotationModel):
    kind: GraphRelationKind
    roles: tuple[AnnotationGraphRole, ...]


class AnnotationGraphFact(AnnotationModel):
    target: AnnotationGraphEntity | AnnotationGraphRelation
    attribute: GraphAttribute | None = None
    metadata_key: str | None = None
    value: str | None = None


class AnnotationGraphChange(AnnotationModel):
    fact: AnnotationGraphFact
    create: bool = True


class AnnotationPublicationFile(AnnotationModel):
    drive_id: str
    item_id: str
    file_name: str


class AnnotationPublicationConflict(ValueError):
    """The saved payload cannot be published without changing other sources' data."""
