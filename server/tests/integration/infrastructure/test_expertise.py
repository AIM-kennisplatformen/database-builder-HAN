from contextlib import closing

from typedb.driver import TransactionType

from domain.models.annotation_publication import (
    AnnotationGraphEntity,
    AnnotationGraphRelation,
    AnnotationGraphRole,
)
from domain.models.expertise import ExpertiseSearchRequest
from infrastructure.expertise import _rank_expertise
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute


def test_expertise_uses_live_typedb_relationships_and_confirmed_files(
    _reset_typedb: None,
) -> None:
    document = AnnotationGraphEntity(kind="document", id='["drive","item"]')
    person = AnnotationGraphEntity(kind="person", id="person-1")
    topic = AnnotationGraphEntity(kind="topic", id="Water safety")
    relations = [
        AnnotationGraphRelation(
            kind="competency",
            roles=(
                AnnotationGraphRole(name="topic", player=topic),
                AnnotationGraphRole(name="subject", player=document),
            ),
        ),
        AnnotationGraphRelation(
            kind="authoring",
            roles=(
                AnnotationGraphRole(name="document", player=document),
                AnnotationGraphRole(name="person", player=person),
            ),
        ),
    ]
    request = ExpertiseSearchRequest(topic=topic.id)
    files = {("drive", "item"): "Hydrology report"}
    with closing(TypeDbClient()) as client:
        with client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                """given $document_id: string;
                insert $topic isa topic, has topic_name "Water safety";
                $document isa document, has document_id == $document_id, has drive_id "drive",
                    has item_id "item", has file_name "Hydrology report";
                $person isa person, has person_id "person-1", has display_name "Casey";
                $topic_relation isa competency, links (topic: $topic, subject: $document);
                """,
                [{"document_id": document.id}],
            )
            transaction.commit()
        with client.sync_transaction(TransactionType.READ) as transaction:
            assert (
                _rank_expertise(transaction, request, relations, {}, files).matches
                == []
            )
        with client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                """given $document_id: string;
                match $document isa document, has document_id == $document_id;
                $person isa person, has person_id "person-1";
                insert $authorship isa authoring, links (document: $document, person: $person);""",
                [{"document_id": document.id}],
            )
            transaction.commit()
        with client.sync_transaction(TransactionType.READ) as transaction:
            assert (
                _rank_expertise(transaction, request, relations, {}, {}).matches == []
            )
            matches = _rank_expertise(
                transaction, request, relations, {}, files
            ).matches

    assert [match.person.label for match in matches] == ["Casey"]
    assert [step.relationship for step in matches[0].path] == [
        "competency",
        "authoring",
    ]
