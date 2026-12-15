"""Delete editor contributions while preserving shared and imported graph facts."""

import json
from contextlib import closing
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = pytest.mark.anyio
TEAM_URL = "/api/v1/documents/groups/group-1/annotation-defaults"
FOLDER_URL = (
    "/api/v1/documents/groups/group-1/drives/channel-drive/items/item-1/annotation"
)
FILE_URL = "/api/v1/documents/groups/group-1/drives/drive-1/items/file-1/annotation"
WORKSPACE_URL = "/api/v1/annotations"
STALE_REVISION = "2000-01-01T00:00:00Z"
EMPTY = {"entities": [], "relations": []}


def _read_graph(query: str) -> list[dict[str, object]]:
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        return list(transaction.query(query).resolve().as_concept_documents())


@pytest.fixture
def imported_topic(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(transaction, 'insert $topic isa topic, has topic_name "Shared topic";')
        transaction.commit()


@pytest.mark.vcr("annotation_delete_team.yaml")
async def test_delete_team_defaults_checks_revision_and_allows_retry(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    saved = await api_client.put(TEAM_URL, json=EMPTY)
    assert saved.status_code == 200
    rejected = await api_client.delete(TEAM_URL, params={"edited_at": STALE_REVISION})
    assert rejected.status_code == 409
    assert (await api_client.get(TEAM_URL)).json() == saved.json()

    revision = saved.json()["edited_at"]
    for _ in range(2):
        deleted = await api_client.delete(TEAM_URL, params={"edited_at": revision})
        assert deleted.status_code == 204
        assert deleted.content == b""
    assert (await api_client.get(TEAM_URL)).json() is None
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_team_defaults")
    assert await cursor.fetchone() == (0,)
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_folder.yaml")
async def test_delete_folder_template_checks_revision_and_allows_retry(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    saved = await api_client.put(FOLDER_URL, json={"payload": EMPTY, "edited_at": None})
    assert saved.status_code == 200
    rejected = await api_client.delete(FOLDER_URL, params={"edited_at": STALE_REVISION})
    assert rejected.status_code == 409
    assert (await api_client.get(FOLDER_URL)).json() == saved.json()

    revision = saved.json()["edited_at"]
    for _ in range(2):
        deleted = await api_client.delete(FOLDER_URL, params={"edited_at": revision})
        assert deleted.status_code == 204
    assert (await api_client.get(FOLDER_URL)).json() is None
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_drive_items")
    assert await cursor.fetchone() == (0,)
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_file.yaml")
async def test_delete_file_withdraws_graph_and_provenance_but_preserves_document_identity(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    document = {"kind": "document", "source": "local", "id": "document-1"}
    person = {"kind": "person", "source": "local", "id": "person-1"}
    payload = {
        "entities": [
            {**document, "title": "Editor title"},
            {**person, "given_name": "Grace", "surname": "Annotator"},
        ],
        "relations": [{"kind": "authoring", "person": person, "document": document}],
    }
    saved = await api_client.put(FILE_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    assert _read_graph(
        'match $person isa person, has given_name $name; fetch {"name": $name};'
    ) == [{"name": "Grace"}]
    stale = await api_client.delete(FILE_URL, params={"edited_at": STALE_REVISION})
    assert stale.status_code == 409
    assert (await api_client.get(FILE_URL)).json() == saved.json()

    deleted = await api_client.delete(
        FILE_URL, params={"edited_at": saved.json()["edited_at"]}
    )
    assert deleted.status_code == 204
    assert (await api_client.get(FILE_URL)).json() is None
    assert _read_graph('match $person isa person; fetch {"kind": "person"};') == []
    assert (
        _read_graph('match $relation isa authoring; fetch {"kind": "authoring"};') == []
    )
    assert (
        _read_graph(
            'match $document isa document, has title $title; fetch {"title": $title};'
        )
        == []
    )
    assert _read_graph(
        "match $document isa document, has document_id $id, has drive_id $drive, has item_id $item, has file_name $name; "
        'fetch {"id": $id, "drive": $drive, "item": $item, "name": $name};'
    ) == [
        {
            "id": json.dumps(["drive-1", "file-1"], separators=(",", ":")),
            "drive": "drive-1",
            "item": "file-1",
            "name": "file-1.pdf",
        }
    ]
    cursor = await postgres.execute(
        """SELECT (SELECT COUNT(*) FROM annotation_drive_items),
                  (SELECT COUNT(*) FROM annotation_publications),
                  (SELECT COUNT(*) FROM annotation_graph_support),
                  (SELECT COUNT(*) FROM annotation_publication_pending),
                  (SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'annotation')"""
    )
    assert await cursor.fetchone() == (0, 0, 0, 0, 0)
    assert (
        await api_client.delete(
            FILE_URL, params={"edited_at": saved.json()["edited_at"]}
        )
    ).status_code == 204
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_shared_sources.yaml")
async def test_delete_keeps_facts_supported_by_another_annotation_and_imported_entities(
    api_client: httpx.AsyncClient,
    imported_topic: None,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    _ = imported_topic
    payload = {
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
    file = await api_client.put(FILE_URL, json={"payload": payload, "edited_at": None})
    assert file.status_code == 200
    standalone_url = f"{WORKSPACE_URL}/{uuid4()}"
    workspace = await api_client.put(
        standalone_url,
        json={"name": "Shared support", "payload": payload, "edited_at": None},
    )
    assert workspace.status_code == 200
    query = 'match $topic isa topic, has topic_name "Shared topic"; (subject: $topic) isa annotated_metadata, has metadata_key "status", has metadata_value $value; fetch {"value": $value};'
    deleted = await api_client.delete(
        FILE_URL, params={"edited_at": file.json()["edited_at"]}
    )
    assert deleted.status_code == 204
    assert _read_graph(query) == [{"value": "active"}]
    deleted = await api_client.delete(
        standalone_url, params={"edited_at": workspace.json()["edited_at"]}
    )
    assert deleted.status_code == 204
    assert _read_graph(query) == []
    assert _read_graph(
        'match $topic isa topic, has topic_name $name; fetch {"name": $name};'
    ) == [{"name": "Shared topic"}]
    assert (await api_client.get(standalone_url)).status_code == 404
    assert (await api_client.get(WORKSPACE_URL)).json() == []
    cursor = await postgres.execute(
        """SELECT (SELECT COUNT(*) FROM annotation_workspace_drafts),
                  (SELECT COUNT(*) FROM annotation_workspace_publications),
                  (SELECT COUNT(*) FROM annotation_workspace_support),
                  (SELECT COUNT(*) FROM graph_provenance WHERE source_type = 'annotation')"""
    )
    assert await cursor.fetchone() == (0, 0, 0, 0)
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_workspace.yaml")
async def test_delete_workspace_checks_revision_and_allows_retry_without_graph_access_checks(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    url = f"{WORKSPACE_URL}/{uuid4()}"
    payload = {
        "entities": [
            {
                "kind": "person",
                "source": "local",
                "id": "person-1",
                "given_name": "Ada",
                "surname": "Editor",
            }
        ],
        "relations": [],
    }
    saved = await api_client.put(
        url, json={"name": "Contact", "payload": payload, "edited_at": None}
    )
    assert saved.status_code == 200
    stale = await api_client.delete(url, params={"edited_at": STALE_REVISION})
    assert stale.status_code == 409
    assert (await api_client.get(url)).json() == saved.json()
    for _ in range(2):
        assert (
            await api_client.delete(
                url, params={"edited_at": saved.json()["edited_at"]}
            )
        ).status_code == 204
    assert (await api_client.get(url)).status_code == 404
    assert (await api_client.get(WORKSPACE_URL)).json() == []
    assert _read_graph('match $person isa person; fetch {"kind": "person"};') == []
    assert all(
        "/memberOf" not in request.uri and "/drives/" not in request.uri
        for request in vcr.requests
    )
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_recovery.yaml")
async def test_delete_recovers_after_graph_commit_and_failed_postgres_removal(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    payload = {
        "entities": [
            {
                "kind": "document",
                "source": "local",
                "id": "document-1",
                "title": "Temporary title",
            }
        ],
        "relations": [],
    }
    saved = await api_client.put(FILE_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    await postgres.execute("""CREATE FUNCTION test_fail_annotation_delete() RETURNS trigger AS $$
        BEGIN RAISE EXCEPTION 'annotation deletion interrupted'; END; $$ LANGUAGE plpgsql""")
    await postgres.execute("""CREATE TRIGGER test_fail_annotation_delete BEFORE DELETE ON annotation_drive_items
        FOR EACH ROW EXECUTE FUNCTION test_fail_annotation_delete()""")
    try:
        failed = await api_client.delete(
            FILE_URL, params={"edited_at": saved.json()["edited_at"]}
        )
    finally:
        await postgres.execute(
            "DROP TRIGGER test_fail_annotation_delete ON annotation_drive_items"
        )
        await postgres.execute("DROP FUNCTION test_fail_annotation_delete()")
    assert failed.status_code == 500
    assert (
        _read_graph(
            'match $document isa document, has title $title; fetch {"title": $title};'
        )
        == []
    )
    cursor = await postgres.execute(
        "SELECT COUNT(*) FROM annotation_publication_pending"
    )
    assert await cursor.fetchone() == (1,)
    recovered = await api_client.delete(
        FILE_URL, params={"edited_at": saved.json()["edited_at"]}
    )
    assert recovered.status_code == 204
    assert (await api_client.get(FILE_URL)).json() is None
    cursor = await postgres.execute("""SELECT (SELECT COUNT(*) FROM annotation_publication_pending),
        (SELECT COUNT(*) FROM annotation_drive_items), (SELECT COUNT(*) FROM annotation_graph_support)""")
    assert await cursor.fetchone() == (0, 0, 0)
    assert _read_graph(
        'match $document isa document, has item_id $item; fetch {"item": $item};'
    ) == [{"item": "file-1"}]
    assert vcr.all_played


@pytest.mark.default_cassette("current_operator.yaml")
@pytest.mark.parametrize(
    ("url", "error_code"),
    [
        pytest.param(
            TEAM_URL,
            "metadata.group_not_accessible",
            marks=pytest.mark.vcr("annotation_nonmember.yaml"),
            id="team-nonmember",
        ),
        pytest.param(
            FOLDER_URL,
            "metadata.group_not_accessible",
            marks=pytest.mark.vcr("annotation_nonmember.yaml"),
            id="item-nonmember",
        ),
        pytest.param(
            FOLDER_URL.replace("channel-drive", "unlisted-drive"),
            "metadata.drive_not_accessible",
            marks=pytest.mark.vcr("annotation_missing_drive.yaml"),
            id="unlisted-drive",
        ),
        pytest.param(
            FOLDER_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr("annotation_outside_root.yaml"),
            id="outside-channel",
        ),
        pytest.param(
            FOLDER_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr("annotation_revoked.yaml"),
            id="revoked-access",
        ),
    ],
)
async def test_delete_requires_current_access_to_the_target(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
    url: str,
    error_code: str,
) -> None:
    response = await api_client.delete(url, params={"edited_at": STALE_REVISION})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == error_code
    cursor = await postgres.execute("""SELECT (SELECT COUNT(*) FROM annotation_team_defaults),
        (SELECT COUNT(*) FROM annotation_drive_items), (SELECT COUNT(*) FROM annotation_publication_pending)""")
    assert await cursor.fetchone() == (0, 0, 0)
    assert vcr.all_played


@pytest.mark.vcr("annotation_delete_validation.yaml")
async def test_delete_requires_an_explicit_valid_revision(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    url = f"{WORKSPACE_URL}/{uuid4()}"
    assert (await api_client.delete(url)).status_code == 422
    assert (
        await api_client.delete(url, params={"edited_at": "invalid"})
    ).status_code == 422
    assert vcr.all_played
