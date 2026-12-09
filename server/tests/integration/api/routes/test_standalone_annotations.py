from contextlib import closing
from datetime import datetime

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
    file = await api_client.put(FILE_URL, json=shared)
    assert file.status_code == 200
    published = await api_client.post(
        FILE_URL + "/publish", json={"edited_at": file.json()["edited_at"]}
    )
    assert published.status_code == 200

    draft = await api_client.post(
        BASE_URL, json={"name": "Workspace support", "payload": shared}
    )
    assert draft.status_code == 201
    url = f"{BASE_URL}/{draft.json()['id']}"
    publication = await api_client.post(
        url + "/publish", json={"edited_at": draft.json()["edited_at"]}
    )
    assert publication.status_code == 200
    metadata_query = """match $topic isa topic, has topic_name "Shared topic";
        (subject: $topic) isa annotated_metadata, has metadata_key "status", has metadata_value $value;
        fetch { "value": $value };"""
    assert _read_graph(metadata_query) == [{"value": "active"}]

    file = await api_client.put(FILE_URL, json=empty)
    assert file.status_code == 200
    withdrawn = await api_client.post(
        FILE_URL + "/publish", json={"edited_at": file.json()["edited_at"]}
    )
    assert withdrawn.status_code == 200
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
    removed = await api_client.post(
        url + "/publish", json={"edited_at": edited.json()["edited_at"]}
    )
    assert removed.status_code == 200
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
async def test_standalone_annotation_create_list_publish_and_search(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    standalone_employer: None,
    vcr: Cassette,
) -> None:
    _ = standalone_employer
    initial = await api_client.get(BASE_URL)
    assert initial.status_code == 200
    assert initial.json() == []
    created = await api_client.post(
        BASE_URL, json={"name": "Research contacts", "payload": _build_payload()}
    )
    assert created.status_code == 201
    annotation = created.json()
    assert annotation["name"] == "Research contacts"
    assert annotation["edited_by"] == "operator"
    assert datetime.fromisoformat(annotation["edited_at"]).tzinfo is not None
    assert annotation["published_at"] is None
    assert annotation["published_revision_at"] is None
    url = f"{BASE_URL}/{annotation['id']}"
    loaded = await api_client.get(url)
    assert loaded.status_code == 200
    assert loaded.json() == annotation
    listed = await api_client.get(BASE_URL)
    assert listed.status_code == 200
    assert listed.json() == [
        {key: value for key, value in annotation.items() if key != "payload"}
    ]

    published = await api_client.post(
        url + "/publish", json={"edited_at": annotation["edited_at"]}
    )
    assert published.status_code == 200
    receipt = published.json()
    assert receipt["edited_at"] == annotation["edited_at"]
    assert receipt["published_by"] == "operator"
    assert datetime.fromisoformat(receipt["published_at"]).tzinfo is not None
    published_draft = await api_client.get(url)
    assert published_draft.status_code == 200
    assert published_draft.json()["published_at"] == receipt["published_at"]
    assert published_draft.json()["published_revision_at"] == annotation["edited_at"]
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
async def test_standalone_stale_edits_and_publish_preserve_latest_draft(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    created = await api_client.post(
        BASE_URL, json={"name": "Initial", "payload": {"entities": [], "relations": []}}
    )
    assert created.status_code == 201
    annotation = created.json()
    url = f"{BASE_URL}/{annotation['id']}"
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
    stale_publish = await api_client.post(
        url + "/publish", json={"edited_at": annotation["edited_at"]}
    )
    assert stale_publish.status_code == 409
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
            "POST",
            "",
            {
                "name": "Document draft",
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
