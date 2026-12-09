import json
from contextlib import closing

import httpx
import pytest
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.default_cassette("current_operator.yaml"),
    pytest.mark.vcr("annotation_publication_shared_support.yaml"),
]


@pytest.fixture
def shared_annotation_subject(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            'insert $person isa person, has person_id "shared-imported-person", has surname "Imported";',
        )
        transaction.commit()


async def test_shared_metadata_remains_until_last_file_withdraws_it(
    api_client: httpx.AsyncClient,
    shared_annotation_subject: None,
    vcr: Cassette,
) -> None:
    _ = shared_annotation_subject
    payload = {
        "entities": [
            {
                "kind": "person",
                "source": "graph",
                "id": "shared-imported-person",
                "metadata": [{"key": "research-area", "value": "Water management"}],
            }
        ],
        "relations": [],
    }
    urls = [
        f"/api/v1/documents/groups/group-1/drives/drive-1/items/{item_id}/annotation"
        for item_id in ("file-1", "file-2")
    ]
    for url in urls:
        saved = await api_client.put(url, json=payload)
        assert saved.status_code == 200
        published = await api_client.post(
            url + "/publish", json={"edited_at": saved.json()["edited_at"]}
        )
        assert published.status_code == 200
        assert _read_subject_metadata() == [{"value": "Water management"}]

    for url, remaining in zip(urls, (1, 0), strict=True):
        saved = await api_client.put(url, json={"entities": [], "relations": []})
        assert saved.status_code == 200
        published = await api_client.post(
            url + "/publish", json={"edited_at": saved.json()["edited_at"]}
        )
        assert published.status_code == 200
        assert len(_read_subject_metadata()) == remaining

    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        documents = list(
            transaction.query(
                """match $document isa document, has document_id $id;
                sort $id;
                fetch { "id": $id };"""
            )
            .resolve()
            .as_concept_documents()
        )
        assert documents == [
            {"id": json.dumps(["drive-1", item_id], separators=(",", ":"))}
            for item_id in ("file-1", "file-2")
        ]
        person = list(
            transaction.query(
                """match $person isa person, has person_id "shared-imported-person",
                  has surname $surname;
                fetch { "surname": $surname };"""
            )
            .resolve()
            .as_concept_documents()
        )
        assert person == [{"surname": "Imported"}]
    assert vcr.all_played


def _read_subject_metadata() -> list[dict[str, object]]:
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        return list(
            transaction.query(
                """match $person isa person, has person_id "shared-imported-person";
                (subject: $person) isa annotated_metadata,
                  has metadata_key "research-area", has metadata_value $value;
                fetch { "value": $value };"""
            )
            .resolve()
            .as_concept_documents()
        )
