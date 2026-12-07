import pytest
from pydantic import ValidationError

from domain.models.annotations import AnnotationPayload


@pytest.mark.parametrize("source", ["local", "graph"])
def test_project_material_rejects_person_in_document_role(source: str) -> None:
    with pytest.raises(ValidationError, match=r"project_material\.document\.kind"):
        _ = AnnotationPayload.model_validate(
            {
                "relations": [
                    {
                        "kind": "project_material",
                        "project": {"kind": "project", "source": "graph", "id": "1"},
                        "document": {"kind": "person", "source": source, "id": "2"},
                    }
                ]
            }
        )


def test_local_reference_must_match_declared_entity_type() -> None:
    with pytest.raises(
        ValidationError, match=r"topic_assignment\.topic must reference a local topic"
    ):
        _ = AnnotationPayload.model_validate(
            {
                "entities": [{"kind": "project", "source": "local", "id": "1"}],
                "relations": [
                    {
                        "kind": "topic_assignment",
                        "topic": {"kind": "topic", "source": "local", "id": "1"},
                        "subject": {"kind": "project", "source": "local", "id": "1"},
                    }
                ],
            }
        )


def test_imported_project_identifier_is_not_an_editor_field() -> None:
    with pytest.raises(ValidationError, match=r"project_id_ubwfris"):
        _ = AnnotationPayload.model_validate(
            {
                "entities": [
                    {
                        "kind": "project",
                        "source": "graph",
                        "id": "1",
                        "project_id_ubwfris": "abc",
                    }
                ]
            }
        )


def test_local_ids_are_unique_across_entity_types() -> None:
    with pytest.raises(ValidationError, match="Duplicate local annotation ID"):
        _ = AnnotationPayload.model_validate(
            {
                "entities": [
                    {"kind": "project", "source": "local", "id": "1"},
                    {"kind": "topic", "source": "local", "id": "1"},
                ]
            }
        )


def test_existing_entity_cannot_have_two_entries_in_one_annotation() -> None:
    with pytest.raises(ValidationError, match="Duplicate annotation entity person"):
        _ = AnnotationPayload.model_validate(
            {
                "entities": [
                    {
                        "kind": "person",
                        "source": "graph",
                        "id": "1",
                        "given_name": "Ada",
                    },
                    {
                        "kind": "person",
                        "source": "graph",
                        "id": "1",
                        "given_name": "Grace",
                    },
                ]
            }
        )
