import json
from uuid import UUID

import pytest
from pydantic import ValidationError

from domain.models.annotations.payload import AnnotationPerson
from domain.models.annotations.publication import AnnotationGraphRelation
from serialization.annotations import (
    annotation_graph_fact_adapter,
    annotation_graph_relation_adapter,
    annotation_payload_adapter,
    document_defaults_adapter,
)


def test_published_fact_and_relation_keep_their_serialized_id_inputs() -> None:
    relation = (
        '{"kind":"interest","roles":['
        '{"name":"subject","player":{"kind":"person","id":"person-1"}},'
        '{"name":"topic","player":{"kind":"topic","id":"Hydrologie é"}}]}'
    )
    fact = f'{{"target":{relation},"attribute":null,"metadata_key":null,"value":null}}'
    stored_fact = annotation_graph_fact_adapter.validate_python(json.loads(fact))

    assert annotation_graph_fact_adapter.dump_json(stored_fact) == fact.encode()
    assert isinstance(stored_fact.target, AnnotationGraphRelation)
    assert (
        annotation_graph_relation_adapter.dump_json(stored_fact.target)
        == relation.encode()
    )


def test_stored_defaults_preserve_assigned_ids_and_omit_absent_ids() -> None:
    assigned = "3b033dfb-ee30-4e31-bd68-f6f07c800ef0"
    defaults = document_defaults_adapter.validate_python(
        {
            "entities": [
                {
                    "kind": "person",
                    "source": "local",
                    "id": "p",
                    "default_entity_id": assigned,
                },
                {"kind": "project", "source": "graph", "id": "project-1"},
            ],
        }
    )

    person = defaults.entities[0]
    assert isinstance(person, AnnotationPerson)
    assert person.default_entity_id == UUID(assigned)
    saved = document_defaults_adapter.dump_python(defaults, mode="json")
    assert saved["entities"][0]["default_entity_id"] == assigned
    assert "default_entity_id" not in saved["entities"][1]
    assert document_defaults_adapter.validate_python(saved) == defaults


@pytest.mark.parametrize("source", ["local", "graph"])
def test_stored_annotation_rejects_person_in_a_document_role(source: str) -> None:
    with pytest.raises(ValidationError, match=r"project_material\.document\.kind"):
        _ = annotation_payload_adapter.validate_python(
            {
                "relations": [
                    {
                        "kind": "project_material",
                        "project": {
                            "kind": "project",
                            "source": "graph",
                            "id": "project-1",
                        },
                        "document": {
                            "kind": "person",
                            "source": source,
                            "id": "person-1",
                        },
                    }
                ]
            }
        )


def test_stored_annotation_rejects_an_imported_project_identifier() -> None:
    with pytest.raises(ValidationError, match="project_id_ubwfris"):
        _ = annotation_payload_adapter.validate_python(
            {
                "entities": [
                    {
                        "kind": "project",
                        "source": "graph",
                        "id": "project-1",
                        "project_id_ubwfris": "import-1",
                    }
                ]
            }
        )
