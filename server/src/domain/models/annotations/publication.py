from dataclasses import dataclass
from datetime import datetime
from typing import Literal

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


@dataclass(frozen=True, kw_only=True)
class AnnotationGraphEntity:
    kind: GraphEntityKind
    id: str


@dataclass(frozen=True, kw_only=True)
class AnnotationGraphRole:
    name: str
    player: AnnotationGraphEntity


@dataclass(frozen=True, kw_only=True)
class AnnotationGraphRelation:
    kind: GraphRelationKind
    roles: tuple[AnnotationGraphRole, ...]


@dataclass(frozen=True, kw_only=True)
class AnnotationGraphFact:
    target: AnnotationGraphEntity | AnnotationGraphRelation
    attribute: GraphAttribute | None = None
    metadata_key: str | None = None
    value: str | None = None


@dataclass(frozen=True, kw_only=True)
class AnnotationGraphChange:
    fact: AnnotationGraphFact
    create: bool = True


@dataclass(frozen=True, kw_only=True)
class AnnotationPublicationFile:
    drive_id: str
    item_id: str
    file_name: str


@dataclass(frozen=True)
class AnnotationPublication:
    edited_at: datetime
    published_at: datetime
    published_by: str


class AnnotationPublicationConflict(ValueError):
    """The saved payload cannot be published without changing other sources' data."""
