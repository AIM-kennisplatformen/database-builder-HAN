from contextlib import closing
from datetime import datetime
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = pytest.mark.anyio
BASE_URL = "/api/v1/annotations"
FILE_URL = "/api/v1/documents/groups/group-1/drives/drive-1/items/file-1/annotation"


@pytest.fixture
def standalone_employer(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            'insert $organization isa department, has provenance_id "existing-lab", has organization_name "Existing lab";',
        )
        transaction.commit()


@pytest.fixture
def shared_topic(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(transaction, 'insert $topic isa topic, has topic_name "Shared topic";')
        transaction.commit()


@pytest.mark.vcr("annotation_workspace_shared_source.yaml")
async def test_file_and_workspace_publications_share_fact_ownership(
    api_client: httpx.AsyncClient, shared_topic: None, vcr: Cassette
) -> None:
    _ = shared_topic
    shared = {
        "entities": [
            {
                "kind": "topic",
                "source": "graph",
                "id": "Shared topic",
                "metadata": [{"key": "status", "value": "active"}],
            }
        ],
        "relations": [],
    }
    empty: dict[str, list[object]] = {"entities": [], "relations": []}
    file = await api_client.put(FILE_URL, json={"payload": shared, "edited_at": None})
    assert file.status_code == 200

    url = f"{BASE_URL}/{uuid4()}"
    draft = await api_client.put(
        url, json={"name": "Workspace support", "payload": shared, "edited_at": None}
    )
    assert draft.status_code == 200
    metadata_query = """match $topic isa topic, has topic_name "Shared topic";
        (subject: $topic) isa annotated_metadata, has metadata_key "status", has metadata_value $value;
        fetch { "value": $value };"""
    assert _read_graph(metadata_query) == [{"value": "active"}]

    file = await api_client.put(
        FILE_URL, json={"payload": empty, "edited_at": file.json()["edited_at"]}
    )
    assert file.status_code == 200
    assert _read_graph(metadata_query) == [{"value": "active"}]

    edited = await api_client.put(
        url,
        json={
            "name": "Workspace support",
            "payload": empty,
            "edited_at": draft.json()["edited_at"],
        },
    )
    assert edited.status_code == 200
    assert _read_graph(metadata_query) == []
    assert vcr.all_played


def _build_payload() -> dict[str, list[dict[str, object]]]:
    person = {"kind": "person", "source": "local", "id": "person-1"}
    project = {"kind": "project", "source": "local", "id": "project-1"}
    topic = {"kind": "topic", "source": "local", "id": "topic-1"}
    card = {"kind": "contact_card", "source": "local", "id": "card-1"}
    return {
        "entities": [
            {**person, "given_name": "Grace", "surname": "Annotator"},
            {
                **project,
                "project_name": "Water survey",
                "project_id_manual": "workspace-water",
            },
            {**topic, "topic_name": "Hydrology"},
            {**card, "mail": "grace@example.test"},
        ],
        "relations": [
            {"kind": "contact_channel", "contactable": person, "information": card},
            {"kind": "project_participation", "person": person, "project": project},
            {"kind": "project_management", "person": person, "project": project},
            {"kind": "interest", "subject": person, "topic": topic},
            {
                "kind": "employment",
                "employee": person,
                "employer": {
                    "kind": "organization",
                    "source": "graph",
                    "id": "existing-lab",
                },
                "job_title": "Researcher",
            },
        ],
    }


@pytest.mark.vcr("annotation_workspace_lifecycle.yaml")
async def test_standalone_annotation_save_list_and_search(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    standalone_employer: None,
    vcr: Cassette,
) -> None:
    _ = standalone_employer
    initial = await api_client.get(BASE_URL)
    assert initial.status_code == 200
    assert initial.json() == []
    url = f"{BASE_URL}/{uuid4()}"
    created = await api_client.put(
        url,
        json={
            "name": "Research contacts",
            "payload": _build_payload(),
            "edited_at": None,
        },
    )
    assert created.status_code == 200
    annotation = created.json()
    assert annotation["name"] == "Research contacts"
    assert annotation["edited_by"] == "operator"
    assert datetime.fromisoformat(annotation["edited_at"]).tzinfo is not None
    assert datetime.fromisoformat(annotation["published_at"]).tzinfo is not None
    assert annotation["published_revision_at"] == annotation["edited_at"]
    loaded = await api_client.get(url)
    assert loaded.status_code == 200
    assert loaded.json() == annotation
    listed = await api_client.get(BASE_URL)
    assert listed.status_code == 200
    assert listed.json() == [
        {key: value for key, value in annotation.items() if key != "payload"}
    ]

    people = _read_graph(
        'match $person isa person, has person_id $id, has given_name "Grace", has surname "Annotator"; fetch { "id": $id };'
    )
    assert len(people) == 1
    for kind, term, entity_id, label in (
        ("person", "Grace", people[0]["id"], "Grace Annotator"),
        ("project", "Water", "workspace-water", "Water survey"),
        ("topic", "Hydrology", "Hydrology", "Hydrology"),
    ):
        response = await api_client.get(
            BASE_URL + "/entities", params={"kind": kind, "q": term, "limit": 1}
        )
        assert response.status_code == 200
        assert response.json() == [
            {"kind": kind, "source": "graph", "id": entity_id, "label": label}
        ]
    assert _read_graph(
        """match
        $person isa person, has given_name "Grace";
        $project isa project, has project_id_manual "workspace-water";
        (person: $person, project: $project) isa! project_participation;
        (person: $person, project: $project) isa project_management;
        $topic isa topic, has topic_name "Hydrology";
        (subject: $person, topic: $topic) isa interest;
        $card isa contact_card, has mail $mail;
        (contactable: $person, information: $card) isa contact_channel;
        $organization isa department, has provenance_id "existing-lab";
        (employee: $person, employer: $organization) isa employment, has job_title $job_title;
        fetch { "mail": $mail, "job_title": $job_title };"""
    ) == [{"mail": "grace@example.test", "job_title": "Researcher"}]
    assert (
        _read_graph('match $document isa document; fetch { "document": "unexpected" };')
        == []
    )
    cursor = await postgres.execute(
        """SELECT published_by, edited_at FROM annotation_workspace_publications WHERE annotation_id = %s""",
        (annotation["id"],),
    )
    assert await cursor.fetchone() == (
        "operator",
        datetime.fromisoformat(annotation["edited_at"]),
    )
    cursor = await postgres.execute(
        """SELECT COUNT(*) FROM annotation_workspace_support AS support
           JOIN annotation_graph_facts AS fact USING (fact_id)
           WHERE support.annotation_id = %s""",
        (annotation["id"],),
    )
    row = await cursor.fetchone()
    assert row is not None
    assert row[0] > 0
    assert vcr.all_played


@pytest.mark.vcr("annotation_workspace_stale.yaml")
async def test_standalone_stale_edits_preserve_latest_saved_annotation(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    url = f"{BASE_URL}/{uuid4()}"
    created = await api_client.put(
        url,
        json={
            "name": "Initial",
            "payload": {"entities": [], "relations": []},
            "edited_at": None,
        },
    )
    assert created.status_code == 200
    annotation = created.json()
    changed = {
        "name": "Latest",
        "payload": {"entities": [], "relations": []},
        "edited_at": annotation["edited_at"],
    }
    updated = await api_client.put(url, json=changed)
    assert updated.status_code == 200
    assert updated.json()["name"] == "Latest"
    assert updated.json()["edited_at"] != annotation["edited_at"]
    stale = await api_client.put(url, json={**changed, "name": "Stale overwrite"})
    assert stale.status_code == 409
    loaded = await api_client.get(url)
    assert loaded.status_code == 200
    assert loaded.json() == updated.json()
    cursor = await postgres.execute(
        "SELECT name, edited_at FROM annotation_workspace_drafts WHERE id = %s",
        (annotation["id"],),
    )
    assert await cursor.fetchone() == (
        "Latest",
        datetime.fromisoformat(updated.json()["edited_at"]),
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM annotation_workspace_publications"
    )
    assert await cursor.fetchone() == (1,)
    assert vcr.all_played


@pytest.mark.vcr("annotation_workspace_save_retry.yaml")
async def test_standalone_save_retry_and_graph_conflict_preserve_committed_snapshot(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    url = f"{BASE_URL}/{uuid4()}"
    request = {
        "name": "Saved topic",
        "payload": {
            "entities": [
                {
                    "kind": "topic",
                    "source": "local",
                    "id": "topic-1",
                    "topic_name": "Saved topic",
                }
            ],
            "relations": [],
        },
        "edited_at": None,
    }
    saved = await api_client.put(url, json=request)
    assert saved.status_code == 200
    retried = await api_client.put(url, json=request)
    assert retried.status_code == 200
    assert retried.json() == saved.json()

    conflict = await api_client.put(
        url,
        json={
            "name": "Unsaved topic",
            "payload": {
                "entities": [
                    {
                        "kind": "topic",
                        "source": "graph",
                        "id": "Missing topic",
                        "metadata": [{"key": "status", "value": "active"}],
                    }
                ],
                "relations": [],
            },
            "edited_at": saved.json()["edited_at"],
        },
    )
    assert conflict.status_code == 409
    loaded = await api_client.get(url)
    assert loaded.status_code == 200
    assert loaded.json() == saved.json()
    assert _read_graph(
        'match $topic isa topic, has topic_name $name; fetch { "name": $name };'
    ) == [{"name": "Saved topic"}]
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM annotation_publication_pending"
    )
    assert await cursor.fetchone() == (0,)
    assert vcr.all_played


async def test_workspace_reads_without_microsoft_graph(
    api_client: httpx.AsyncClient,
) -> None:
    listed = await api_client.get(BASE_URL)
    assert listed.status_code == 200
    assert listed.json() == []
    missing = await api_client.get(BASE_URL + "/00000000-0000-0000-0000-000000000001")
    assert missing.status_code == 404
    matches = await api_client.get(
        BASE_URL + "/entities", params={"kind": "person", "q": "Grace"}
    )
    assert matches.status_code == 200
    assert matches.json() == []


def _read_graph(query: str) -> list[dict[str, object]]:
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        return list(transaction.query(query).resolve().as_concept_documents())


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        pytest.param(
            "PUT",
            "/00000000-0000-0000-0000-000000000001",
            {
                "name": "Document draft",
                "edited_at": None,
                "payload": {
                    "entities": [
                        {
                            "kind": "document",
                            "source": "local",
                            "id": "document-1",
                            "title": "Outside scope",
                        }
                    ],
                    "relations": [],
                },
            },
            marks=pytest.mark.vcr("current_operator.yaml"),
        ),
        ("GET", "/entities?kind=document&q=Research", None),
    ],
)
async def test_standalone_rejects_document_scope(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    method: str,
    path: str,
    body: dict[str, object] | None,
) -> None:
    response = await api_client.request(method, BASE_URL + path, json=body)
    assert response.status_code == 422
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_workspace_drafts")
    assert await cursor.fetchone() == (0,)
