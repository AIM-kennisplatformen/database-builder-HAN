"""Edit document relations before assigning their document role to a file."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from uuid import uuid4

from domain.models.annotations.payload import (
    AnnotationDocument,
    AnnotationPayload,
    AnnotationPerson,
    AnnotationProject,
    AnnotationRelation,
    annotation_roles,
)

_DOCUMENT_DEFAULT_RELATIONS = frozenset(
    {"project_material", "document_contribution", "authoring", "topic_assignment"}
)


@dataclass(frozen=True, kw_only=True)
class DocumentDefaultsPayload(AnnotationPayload):
    def __post_init__(self) -> None:
        super().__post_init__()
        self.validate_default_document()

    def validate_default_document(self) -> None:
        documents = [
            entity for entity in self.entities if isinstance(entity, AnnotationDocument)
        ]
        if len(documents) > 1 or any(
            entity.source != "local" or entity.title is not None or entity.metadata
            for entity in documents
        ):
            raise ValueError(
                "A template may have one placeholder document without fields"
            )
        if any(entity.kind == "contact_card" for entity in self.entities):
            raise ValueError(
                "Document defaults can only contain projects, people, and topics"
            )
        for relation in self.relations:
            if relation.kind not in _DOCUMENT_DEFAULT_RELATIONS:
                raise ValueError("Unsupported document default relation")
            if not any(
                player.kind == "document"
                and player.source == "local"
                and documents
                and player.id == documents[0].id
                for _, player in annotation_roles(relation)
            ):
                raise ValueError("A default relation must use the placeholder document")

    def assign_entity_ids(self) -> DocumentDefaultsPayload:
        return replace(
            self,
            entities=tuple(
                replace(entity, default_entity_id=uuid4())
                if isinstance(entity, (AnnotationPerson, AnnotationProject))
                and entity.source == "local"
                and entity.default_entity_id is None
                else entity
                for entity in self.entities
            ),
        )

    def with_relations(
        self, relations: Iterable[AnnotationRelation]
    ) -> AnnotationPayload:
        selected = tuple(relations)
        references = {
            (player.kind, player.source, player.id)
            for relation in selected
            for _, player in annotation_roles(relation)
        }
        return AnnotationPayload(
            entities=tuple(
                entity
                for entity in self.entities
                if (entity.kind, entity.source, entity.id) in references
            ),
            relations=selected,
        )
