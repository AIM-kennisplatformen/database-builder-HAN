"""Edit document relations before assigning their document role to a file."""

from collections.abc import Iterable
from typing import Self
from uuid import uuid4

from pydantic import model_validator

from domain.models.annotations import (
    AnnotationDocument,
    AnnotationPayload,
    AnnotationPerson,
    AnnotationProject,
    AnnotationReference,
    AnnotationRelation,
)

_DOCUMENT_DEFAULT_RELATIONS = frozenset(
    {"project_material", "document_contribution", "authoring", "topic_assignment"}
)


class DocumentDefaultsPayload(AnnotationPayload):
    @model_validator(mode="after")
    def validate_default_document(self) -> Self:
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
                isinstance(player, AnnotationReference)
                and player.kind == "document"
                and player.source == "local"
                and documents
                and player.id == documents[0].id
                for _, player in relation
            ):
                raise ValueError("A default relation must use the placeholder document")
        return self

    def assign_entity_ids(self) -> DocumentDefaultsPayload:
        return self.model_copy(
            update={
                "entities": tuple(
                    entity.model_copy(update={"default_entity_id": uuid4()})
                    if isinstance(entity, (AnnotationPerson, AnnotationProject))
                    and entity.source == "local"
                    and entity.default_entity_id is None
                    else entity
                    for entity in self.entities
                )
            }
        )

    def with_relations(
        self, relations: Iterable[AnnotationRelation]
    ) -> AnnotationPayload:
        selected = tuple(relations)
        references = {
            (player.kind, player.source, player.id)
            for relation in selected
            for _, player in relation
            if isinstance(player, AnnotationReference)
        }
        return AnnotationPayload(
            entities=tuple(
                entity
                for entity in self.entities
                if (entity.kind, entity.source, entity.id) in references
            ),
            relations=selected,
        )
