import pytest

from domain.models.annotations.payload import (
    AnnotationPayload,
    AnnotationPerson,
    AnnotationProject,
    AnnotationReference,
    AnnotationTopic,
    AnnotationTopicAssignment,
)


def test_local_reference_must_match_declared_entity_type() -> None:
    with pytest.raises(
        ValueError, match=r"topic_assignment\.topic must reference a local topic"
    ):
        _ = AnnotationPayload(
            entities=(AnnotationProject(kind="project", source="local", id="1"),),
            relations=(
                AnnotationTopicAssignment(
                    kind="topic_assignment",
                    topic=AnnotationReference(kind="topic", source="local", id="1"),
                    subject=AnnotationReference(kind="project", source="local", id="1"),
                ),
            ),
        )


def test_local_ids_are_unique_across_entity_types() -> None:
    with pytest.raises(ValueError, match="Duplicate local annotation ID"):
        _ = AnnotationPayload(
            entities=(
                AnnotationProject(kind="project", source="local", id="1"),
                AnnotationTopic(kind="topic", source="local", id="1"),
            ),
        )


def test_existing_entity_cannot_have_two_entries_in_one_annotation() -> None:
    with pytest.raises(ValueError, match="Duplicate annotation entity person"):
        _ = AnnotationPayload(
            entities=(
                AnnotationPerson(
                    kind="person", source="graph", id="1", given_name="Ada"
                ),
                AnnotationPerson(
                    kind="person", source="graph", id="1", given_name="Grace"
                ),
            ),
        )
