from datetime import datetime
from hashlib import sha256
from json import dumps
from uuid import UUID

from domain.models.annotations.publication import (
    AnnotationGraphChange,
    AnnotationGraphFact,
    AnnotationPublicationFile,
)
from serialization.annotations import (
    AnnotationModel,
    AnnotationPayloadValue,
    annotation_graph_fact_adapter,
)


def build_annotation_fact_id(fact: AnnotationGraphFact) -> str:
    return sha256(annotation_graph_fact_adapter.dump_json(fact)).hexdigest()


class AnnotationPublicationFact(AnnotationModel):
    fact_id: str
    fact: AnnotationGraphFact
    created_by_annotation: bool


class AnnotationPublicationIntent(AnnotationModel):
    drive_id: str | None = None
    item_id: str | None = None
    file_name: str | None = None
    standalone_id: UUID | None = None
    edited_at: datetime
    published_by: str
    changes: tuple[AnnotationGraphChange, ...]
    facts: tuple[AnnotationPublicationFact, ...]
    removals: tuple[AnnotationGraphFact, ...]
    payload: AnnotationPayloadValue
    standalone_name: str | None = None
    delete: bool = False

    @property
    def file(self) -> AnnotationPublicationFile | None:
        if self.standalone_id is not None or self.delete:
            return None
        if self.drive_id is None or self.item_id is None or self.file_name is None:
            raise RuntimeError(
                "The file publication intent is missing its SharePoint identity"
            )
        return AnnotationPublicationFile(
            drive_id=self.drive_id, item_id=self.item_id, file_name=self.file_name
        )

    @property
    def source_id(self) -> str:
        if self.standalone_id is not None:
            return str(self.standalone_id)
        return dumps(
            [self.drive_id, self.item_id], ensure_ascii=False, separators=(",", ":")
        )
