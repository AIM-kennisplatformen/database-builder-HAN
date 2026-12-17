import json
from contextlib import closing
from dataclasses import asdict

from typedb.driver import Transaction, TransactionType

from domain.models.annotations.publication import (
    AnnotationGraphEntity,
    AnnotationGraphFact,
    AnnotationGraphRelation,
    AnnotationGraphRole,
)
from domain.ports.expertise.search import ExpertiseMatch, ExpertiseSearchRequest
from infrastructure.annotations.publication.intent import build_annotation_fact_id
from infrastructure.expertise.candidates import read_expertise_candidates
from infrastructure.expertise.typedb import _rank_expertise, _select_authorized_links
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
                AnnotationGraphRole(name="subject", player=document),
                AnnotationGraphRole(name="topic", player=topic),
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
    contact = AnnotationGraphEntity(kind="contact_card", id="contact-1")
    relationship_facts = [
        AnnotationGraphFact(target=relation) for relation in relations
    ]
    facts = [
        *relationship_facts,
        AnnotationGraphFact(
            target=document, attribute="title", value="Flood assessment"
        ),
        AnnotationGraphFact(
            target=AnnotationGraphRelation(
                kind="contact_channel",
                roles=(
                    AnnotationGraphRole(name="contactable", player=person),
                    AnnotationGraphRole(name="information", player=contact),
                ),
            )
        ),
        AnnotationGraphFact(
            target=contact, attribute="mail", value="casey@example.org"
        ),
    ]
    request = ExpertiseSearchRequest(topic=topic.id)
    document_names = {document.id: "Hydrology report"}

    def find_matches(
        transaction: Transaction,
        authorized_facts: list[AnnotationGraphFact],
        accessible_documents: dict[str, str],
    ) -> list[ExpertiseMatch]:
        candidates = read_expertise_candidates(transaction, request)
        links = _select_authorized_links(
            candidates,
            {build_annotation_fact_id(fact) for fact in authorized_facts},
            set(),
            accessible_documents,
        )
        return _rank_expertise(
            transaction,
            request,
            links,
            accessible_documents,
            authorized_facts,
            {"channel-2"},
        ).matches

    with closing(TypeDbClient()) as client:
        with client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                """given $document_id: string;
                insert $topic isa topic, has topic_name "Water safety";
                $document isa document, has document_id == $document_id, has drive_id "drive",
                    has item_id "item", has file_name "Hydrology report", has title "Flood assessment";
                $person isa person, has person_id "person-1", has display_name "Casey";
                $topic_relation isa competency, links (topic: $topic, subject: $document);
                """,
                [{"document_id": document.id}],
            )
            transaction.commit()
        with client.sync_transaction(TransactionType.READ) as transaction:
            assert find_matches(transaction, facts, document_names) == []
        with client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                """given $document_id: string;
                match $document isa document, has document_id == $document_id;
                $person isa person, has person_id "person-1";
                insert $authorship isa authoring, links (document: $document, person: $person);
                $card isa contact_card, has provenance_id "contact-1", has mail "casey@example.org",
                    has phone "private phone";
                $channel isa contact_channel, has provenance_id "channel-1",
                    links (contactable: $person, information: $card);
                $directory_card isa contact_card, has provenance_id "contact-2",
                    has mail "casey@directory.example.org";
                $directory_channel isa contact_channel, has provenance_id "channel-2",
                    links (contactable: $person, information: $directory_card);""",
                [{"document_id": document.id}],
            )
            transaction.commit()
        with client.sync_transaction(TransactionType.READ) as transaction:
            assert find_matches(transaction, facts, {}) == []
            matches = find_matches(transaction, facts, document_names)
            restricted = find_matches(transaction, relationship_facts, document_names)[
                0
            ]

    assert asdict(restricted.path[0].target)["title"] is None
    assert [channel.emails for channel in restricted.person.contact_channels] == [
        ("casey@directory.example.org",),
    ]
    assert [match.person.name for match in matches] == ["Casey"]
    assert [channel.emails for channel in matches[0].person.contact_channels] == [
        ("casey@example.org",),
        ("casey@directory.example.org",),
    ]
    assert asdict(matches[0].path[0].target) == {
        "kind": "document",
        "file_name": "Hydrology report",
        "title": "Flood assessment",
    }
    result = json.dumps(asdict(matches[0]))
    for internal in (
        '"id"',
        "person-1",
        "contact-1",
        "contact-2",
        "channel-1",
        "channel-2",
    ):
        assert internal not in result
    assert "private phone" not in result
    assert [step.relationship for step in matches[0].path] == [
        "competency",
        "authoring",
    ]
