import json
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from typing import cast

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = [pytest.mark.anyio, pytest.mark.default_cassette("current_operator.yaml")]
ITEM_URL = (
    "/api/v1/documents/groups/group-1/drives/channel-drive/items/item-1/annotation"
)
DOCUMENT_ID = json.dumps(["channel-drive", "item-1"], separators=(",", ":"))


@pytest.fixture
def imported_person_graph(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            """insert
            $person isa person, has person_id "imported-person",
              has given_name "Ada", has surname "Imported";
            $topic isa topic, has topic_name "Existing research";
            (subject: $person, topic: $topic) isa interest,
              has provenance_id "imported-interest";""",
        )
        transaction.commit()


def _build_payload() -> dict[str, list[dict[str, object]]]:
    return {
        "entities": [
            {
                "kind": "document",
                "source": "local",
                "id": "document-1",
                "title": "Editor title",
            },
            {
                "kind": "person",
                "source": "local",
                "id": "person-1",
                "given_name": "Grace",
                "surname": "Annotator",
            },
            {
                "kind": "contact_card",
                "source": "local",
                "id": "card-1",
                "mail": "grace@example.test",
            },
        ],
        "relations": [
            {
                "kind": "contact_channel",
                "contactable": {"kind": "person", "source": "local", "id": "person-1"},
                "information": {
                    "kind": "contact_card",
                    "source": "local",
                    "id": "card-1",
                },
            },
            {
                "kind": "authoring",
                "document": {"kind": "document", "source": "local", "id": "document-1"},
                "person": {
                    "kind": "person",
                    "source": "graph",
                    "id": "imported-person",
                },
            },
        ],
    }


@pytest.mark.vcr("annotation_publication_lifecycle.yaml")
async def test_save_replace_and_clear_immediately_publish_and_preserve_external_graph_facts(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    imported_person_graph: None,
    vcr: Cassette,
) -> None:
    _ = imported_person_graph
    payload = _build_payload()
    saved = await api_client.put(ITEM_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    publication = saved.json()
    assert publication["edited_by"] == "operator"
    assert datetime.fromisoformat(publication["edited_at"]).tzinfo is not None
    assert (await api_client.get(ITEM_URL)).json() == publication
    assert _read_document() == [
        {
            "id": DOCUMENT_ID,
            "drive": "channel-drive",
            "item": "item-1",
            "file_name": "Research.pdf",
            "title": "Editor title",
        }
    ]
    assert _read_graph(
        """match $person isa person, has given_name "Grace", has surname "Annotator";
        $card isa contact_card, has mail $mail;
        (contactable: $person, information: $card) isa contact_channel;
        fetch { "mail": $mail };"""
    ) == [{"mail": "grace@example.test"}]
    first_support = await _read_support(postgres)
    assert first_support
    await _assert_publication_receipt(postgres, publication)
    graph_before = _read_graph_counts()

    repeated = await api_client.put(
        ITEM_URL, json={"payload": payload, "edited_at": None}
    )
    assert repeated.status_code == 200
    assert repeated.json()["edited_at"] == publication["edited_at"]
    assert await _read_support(postgres) == first_support
    assert _read_graph_counts() == graph_before

    changed = deepcopy(payload)
    entities = changed["entities"]
    relations = changed["relations"]
    assert isinstance(entities, list)
    assert isinstance(relations, list)
    entities[0]["title"] = "Revised title"
    relations[1] = {
        "kind": "document_contribution",
        "document": {"kind": "document", "source": "local", "id": "document-1"},
        "person": {"kind": "person", "source": "local", "id": "person-1"},
    }
    replaced = await api_client.put(
        ITEM_URL, json={"payload": changed, "edited_at": saved.json()["edited_at"]}
    )
    assert replaced.status_code == 200
    assert _read_document()[0]["title"] == "Revised title"
    assert (
        _read_graph('match $relation isa! authoring; fetch { "kind": "authoring" };')
        == []
    )
    assert _read_graph(
        """match $person isa person, has given_name "Grace";
        $document isa document, has document_id $id;
        (document: $document, person: $person) isa! document_contribution;
        fetch { "document": $id };"""
    ) == [{"document": DOCUMENT_ID}]
    _assert_imported_person_preserved()
    await _assert_publication_receipt(postgres, replaced.json())

    withdrawn = await api_client.put(
        ITEM_URL,
        json={
            "payload": {"entities": [], "relations": []},
            "edited_at": replaced.json()["edited_at"],
        },
    )
    assert withdrawn.status_code == 200
    assert _read_graph_counts() == {
        "person": 1,
        "document": 1,
        "contact_card": 0,
        "contact_channel": 0,
        "authoring": 0,
        "document_contribution": 0,
        "interest": 1,
    }
    assert _read_document() == []
    _assert_imported_person_preserved()
    assert vcr.all_played


@pytest.mark.vcr("annotation_publication_conflict.yaml")
async def test_save_rejects_imported_attribute_changes_without_saved_snapshot_or_graph_writes(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    imported_person_graph: None,
    vcr: Cassette,
) -> None:
    _ = imported_person_graph
    payload = _build_payload()
    entities = payload["entities"]
    assert isinstance(entities, list)
    entities.append(
        {
            "kind": "person",
            "source": "graph",
            "id": "imported-person",
            "surname": "Editor overwrite",
        }
    )
    before = _read_graph_counts()
    response = await api_client.put(
        ITEM_URL, json={"payload": payload, "edited_at": None}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "annotation.publication_conflict"
    assert _read_graph_counts() == before
    _assert_imported_person_preserved()
    assert _read_document() == []
    assert (await api_client.get(ITEM_URL)).json() is None
    cursor = await postgres.execute(
        """SELECT (SELECT COUNT(*) FROM annotation_publications),
                  (SELECT COUNT(*) FROM annotation_graph_support),
                  (SELECT COUNT(*) FROM annotation_publication_pending)"""
    )
    assert await cursor.fetchone() == (0, 0, 0)
    assert vcr.all_played


def _read_graph(query: str) -> list[dict[str, object]]:
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        return list(transaction.query(query).resolve().as_concept_documents())


def _read_document() -> list[dict[str, object]]:
    return _read_graph(
        """match $document isa document, has document_id $id,
          has drive_id $drive, has item_id $item, has file_name $file_name, has title $title;
        fetch { "id": $id, "drive": $drive, "item": $item,
                "file_name": $file_name, "title": $title };"""
    )


def _read_graph_counts() -> dict[str, int]:
    return {
        kind: len(
            _read_graph(f'match $entity isa! {kind}; fetch {{ "kind": "{kind}" }};')
        )
        for kind in (
            "person",
            "document",
            "contact_card",
            "contact_channel",
            "authoring",
            "document_contribution",
            "interest",
        )
    }


def _assert_imported_person_preserved() -> None:
    assert _read_graph(
        """match $person isa person, has person_id "imported-person",
          has given_name $given, has surname $surname;
        $topic isa topic, has topic_name $topic_name;
        (subject: $person, topic: $topic) isa interest, has provenance_id "imported-interest";
        fetch { "given_name": $given, "surname": $surname, "topic": $topic_name };"""
    ) == [{"given_name": "Ada", "surname": "Imported", "topic": "Existing research"}]


async def _read_support(postgres: AsyncConnection) -> list[tuple[object, ...]]:
    cursor = await postgres.execute(
        """SELECT support.fact_id, fact.fact, fact.created_by_annotation
           FROM annotation_graph_support AS support JOIN annotation_graph_facts AS fact USING (fact_id)
           WHERE support.drive_id = 'channel-drive' AND support.item_id = 'item-1'
           ORDER BY support.fact_id"""
    )
    return cast(list[tuple[object, ...]], await cursor.fetchall())


async def _assert_publication_receipt(
    postgres: AsyncConnection, response: dict[str, object]
) -> None:
    cursor = await postgres.execute(
        """SELECT edited_at, published_at, published_by FROM annotation_publications
           WHERE drive_id = 'channel-drive' AND item_id = 'item-1'"""
    )
    row = await cursor.fetchone()
    assert row is not None
    assert row[0] == datetime.fromisoformat(str(response["edited_at"]))
    assert row[1].tzinfo is not None
    assert row[2] == response["edited_by"]
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM annotation_publication_pending"
    )
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr("annotation_publication_stale.yaml")
async def test_save_rejects_stale_revision_and_preserves_latest_snapshot(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    imported_person_graph: None,
    vcr: Cassette,
) -> None:
    _ = imported_person_graph
    payload = _build_payload()
    saved = await api_client.put(ITEM_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    payload["entities"][0]["title"] = "Another editor's saved title"
    latest = await api_client.put(
        ITEM_URL, json={"payload": payload, "edited_at": saved.json()["edited_at"]}
    )
    assert latest.status_code == 200
    assert latest.json()["edited_at"] != saved.json()["edited_at"]

    payload["entities"][0]["title"] = "Stale editor title"
    response = await api_client.put(
        ITEM_URL, json={"payload": payload, "edited_at": saved.json()["edited_at"]}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "annotation.publication_conflict"
    assert _read_document()[0]["title"] == "Another editor's saved title"
    assert (await api_client.get(ITEM_URL)).json() == latest.json()
    _assert_imported_person_preserved()
    cursor = await postgres.execute(
        """SELECT payload, edited_at FROM annotation_drive_items
           WHERE drive_id = 'channel-drive' AND item_id = 'item-1'"""
    )
    row = await cursor.fetchone()
    assert row is not None
    assert row[0] == latest.json()["payload"]
    assert row[1] == datetime.fromisoformat(latest.json()["edited_at"])
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_publications")
    assert await cursor.fetchone() == (1,)
    assert vcr.all_played


@pytest.mark.vcr("annotation_publication_recovery.yaml")
async def test_save_recovers_after_graph_commit_and_failed_receipt(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    imported_person_graph: None,
    vcr: Cassette,
) -> None:
    _ = imported_person_graph
    body = {"payload": _build_payload(), "edited_at": None}
    _ = await postgres.execute(
        """CREATE FUNCTION test_fail_annotation_receipt() RETURNS trigger AS $$
           BEGIN RAISE EXCEPTION 'annotation receipt interrupted'; END;
           $$ LANGUAGE plpgsql"""
    )
    _ = await postgres.execute(
        """CREATE TRIGGER test_fail_annotation_receipt BEFORE INSERT ON annotation_publications
           FOR EACH ROW EXECUTE FUNCTION test_fail_annotation_receipt()"""
    )
    try:
        failed = await api_client.put(ITEM_URL, json=body)
    finally:
        _ = await postgres.execute(
            "DROP TRIGGER test_fail_annotation_receipt ON annotation_publications"
        )
        _ = await postgres.execute("DROP FUNCTION test_fail_annotation_receipt()")
    assert failed.status_code == 500
    assert _read_document()[0]["title"] == "Editor title"
    assert await _read_support(postgres) == []
    assert (await api_client.get(ITEM_URL)).json() is None
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM annotation_publication_pending"
    )
    assert await cursor.fetchone() == (1,)
    graph_before = _read_graph_counts()

    recovered = await api_client.put(ITEM_URL, json=body)
    assert recovered.status_code == 200
    assert _read_graph_counts() == graph_before
    assert await _read_support(postgres)
    await _assert_publication_receipt(postgres, recovered.json())
    assert vcr.all_played


@pytest.mark.vcr("annotation_direct_save_conflict.yaml")
async def test_conflicting_replacement_preserves_the_saved_graph_and_snapshot(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    imported_person_graph: None,
    vcr: Cassette,
) -> None:
    _ = imported_person_graph
    payload = _build_payload()
    saved = await api_client.put(ITEM_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    graph_before = _read_graph_counts()
    support_before = await _read_support(postgres)
    payload["entities"][0]["title"] = "Rejected replacement"
    payload["entities"].append(
        {
            "kind": "person",
            "source": "graph",
            "id": "imported-person",
            "surname": "Overwrite",
        }
    )
    rejected = await api_client.put(
        ITEM_URL, json={"payload": payload, "edited_at": saved.json()["edited_at"]}
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "annotation.publication_conflict"
    assert (await api_client.get(ITEM_URL)).json() == saved.json()
    assert _read_document()[0]["title"] == "Editor title"
    assert _read_graph_counts() == graph_before
    assert await _read_support(postgres) == support_before
    _assert_imported_person_preserved()
    await _assert_publication_receipt(postgres, saved.json())
    assert vcr.all_played


@pytest.mark.vcr("annotation_unpublished_snapshot.yaml")
async def test_file_read_omits_a_snapshot_that_has_no_successful_publication(
    api_client: httpx.AsyncClient, postgres: AsyncConnection, vcr: Cassette
) -> None:
    _ = api_client
    _ = await postgres.execute(
        """INSERT INTO annotation_drive_items (drive_id, item_id, payload, edited_by)
           VALUES ('channel-drive', 'item-1', '{"entities": [], "relations": []}'::jsonb, 'editor')"""
    )
    response = await api_client.get(ITEM_URL)
    assert response.status_code == 200
    assert response.json() is None
    assert _read_document() == []
    assert vcr.all_played
