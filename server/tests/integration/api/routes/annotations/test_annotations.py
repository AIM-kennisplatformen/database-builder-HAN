from datetime import datetime

import httpx
import pytest
from psycopg import AsyncConnection
from vcr.cassette import Cassette

pytestmark = pytest.mark.default_cassette("current_operator.yaml")

TEAM_URL = "/api/v1/documents/groups/group-1/annotation-defaults"
ITEM_URL = (
    "/api/v1/documents/groups/group-1/drives/channel-drive/items/item-1/annotation"
)
PAYLOAD = {
    "entities": [
        {
            "kind": "person",
            "source": "local",
            "id": "editor-person",
            "given_name": "Ada",
            "surname": "Lovelace",
            "metadata": [{"key": "context", "value": "Research contact"}],
        }
    ],
    "relations": [
        {
            "kind": "interest",
            "subject": {"kind": "person", "source": "local", "id": "editor-person"},
            "topic": {"kind": "topic", "source": "graph", "id": "topic-research"},
        }
    ],
}


@pytest.mark.anyio
@pytest.mark.vcr("annotation_defaults.yaml")
async def test_team_defaults_read_save_and_replace(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    initial = await api_client.get(TEAM_URL)
    assert initial.status_code == 200
    assert initial.headers["Cache-Control"] == "no-store"
    assert initial.json() is None
    saved = await api_client.put(TEAM_URL, json=PAYLOAD)
    assert saved.status_code == 200
    annotation = saved.json()
    assert annotation["payload"] == PAYLOAD
    assert annotation["edited_by"] == "operator"
    first_edit = datetime.fromisoformat(annotation["edited_at"])
    assert first_edit.tzinfo is not None
    assert (await api_client.get(TEAM_URL)).json() == annotation
    replacement = await api_client.put(TEAM_URL, json={"entities": [], "relations": []})
    assert replacement.status_code == 200
    assert replacement.json()["payload"] == {"entities": [], "relations": []}
    assert replacement.json()["edited_by"] == "operator"
    assert datetime.fromisoformat(replacement.json()["edited_at"]) >= first_edit
    assert (await api_client.get(TEAM_URL)).json() == replacement.json()
    cursor = await postgres.execute(
        "SELECT group_id, payload, edited_by FROM annotation_team_defaults"
    )
    assert await cursor.fetchall() == [
        ("group-1", {"entities": [], "relations": []}, "operator")
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.parametrize(
    "item_kind",
    [
        pytest.param("file", marks=pytest.mark.vcr("annotation_item_file.yaml")),
        pytest.param("folder", marks=pytest.mark.vcr("annotation_item_folder.yaml")),
    ],
)
async def test_live_channel_file_and_folder_annotations_read_save_and_replace(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
    item_kind: str,
) -> None:
    payload = (
        {
            "entities": [
                {
                    "kind": "document",
                    "source": "local",
                    "id": "document-1",
                    "title": "Research",
                    "metadata": [],
                }
            ],
            "relations": [],
        }
        if item_kind == "file"
        else PAYLOAD
    )
    initial = await api_client.get(ITEM_URL)
    assert initial.status_code == 200
    assert initial.json() is None
    saved = await api_client.put(ITEM_URL, json={"payload": payload, "edited_at": None})
    assert saved.status_code == 200
    assert saved.json()["payload"] == payload
    assert saved.json()["edited_by"] == "operator"
    assert datetime.fromisoformat(saved.json()["edited_at"]).tzinfo is not None
    assert (await api_client.get(ITEM_URL)).json() == saved.json()
    replacement = await api_client.put(
        ITEM_URL,
        json={
            "payload": {"entities": [], "relations": []},
            "edited_at": saved.json()["edited_at"],
        },
    )
    assert replacement.status_code == 200
    assert replacement.json()["payload"] == {"entities": [], "relations": []}
    assert (await api_client.get(ITEM_URL)).json() == replacement.json()
    cursor = await postgres.execute(
        "SELECT drive_id, item_id, payload, edited_by FROM annotation_drive_items"
    )
    assert await cursor.fetchall() == [
        ("channel-drive", "item-1", {"entities": [], "relations": []}, "operator")
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.parametrize("method", ["GET", "PUT"])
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
            ITEM_URL,
            "metadata.group_not_accessible",
            marks=pytest.mark.vcr("annotation_nonmember.yaml"),
            id="item-nonmember",
        ),
        pytest.param(
            ITEM_URL.replace("channel-drive", "unlisted-drive"),
            "metadata.drive_not_accessible",
            marks=pytest.mark.vcr("annotation_missing_drive.yaml"),
            id="unlisted-drive",
        ),
        pytest.param(
            ITEM_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr("annotation_outside_root.yaml"),
            id="outside-channel-root",
        ),
        pytest.param(
            ITEM_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr("annotation_foreign_parent.yaml"),
            id="foreign-drive-parent",
        ),
        pytest.param(
            ITEM_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr("annotation_revoked.yaml"),
            id="revoked-item",
        ),
    ],
)
async def test_annotation_reads_and_writes_reject_inaccessible_targets(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
    method: str,
    url: str,
    error_code: str,
) -> None:
    body = PAYLOAD if url == TEAM_URL else {"payload": PAYLOAD, "edited_at": None}
    response = await api_client.request(
        method, url, json=body if method == "PUT" else None
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == error_code
    assert "Private Graph details" not in response.text
    await _assert_annotations_empty(postgres)
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("annotation_revoked_after_save.yaml")
async def test_revoked_item_hides_saved_annotation_and_preserves_it_on_rejected_edit(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    vcr: Cassette,
) -> None:
    saved = await api_client.put(
        ITEM_URL, json={"payload": {"entities": [], "relations": []}, "edited_at": None}
    )
    assert saved.status_code == 200
    for method in ("GET", "PUT"):
        response = await api_client.request(
            method,
            ITEM_URL,
            json={
                "payload": {"entities": [], "relations": []},
                "edited_at": saved.json()["edited_at"],
            }
            if method == "PUT"
            else None,
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "annotation.item_not_accessible"
    cursor = await postgres.execute(
        "SELECT payload, edited_by, edited_at FROM annotation_drive_items"
    )
    row = await cursor.fetchone()
    assert row is not None
    assert row[0] == saved.json()["payload"]
    assert row[1] == "operator"
    assert row[2] == datetime.fromisoformat(saved.json()["edited_at"])
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.parametrize(
    "url",
    [
        pytest.param(
            TEAM_URL, marks=pytest.mark.vcr("annotation_validation_team.yaml")
        ),
        pytest.param(
            ITEM_URL, marks=pytest.mark.vcr("annotation_validation_item.yaml")
        ),
    ],
)
@pytest.mark.parametrize(
    "payload",
    [
        {"entities": [], "relations": [], "edited_by": "another-user"},
        {"entities": [{"kind": "unrecognized", "source": "local", "id": "x"}]},
        {
            "entities": [],
            "relations": [
                {
                    "kind": "interest",
                    "subject": {"kind": "person", "source": "local", "id": "missing"},
                    "topic": {"kind": "topic", "source": "graph", "id": "topic"},
                }
            ],
        },
    ],
    ids=["editor-override", "unknown-kind", "dangling-local-reference"],
)
async def test_annotation_payload_validation_rejects_invalid_edits(
    api_client: httpx.AsyncClient,
    postgres: AsyncConnection,
    url: str,
    payload: dict[str, object],
) -> None:
    body = payload if url == TEAM_URL else {"payload": payload, "edited_at": None}
    response = await api_client.put(url, json=body)
    assert response.status_code == 422
    await _assert_annotations_empty(postgres)


async def _assert_annotations_empty(postgres: AsyncConnection) -> None:
    cursor = await postgres.execute(
        """SELECT (SELECT COUNT(*) FROM annotation_team_defaults),
                  (SELECT COUNT(*) FROM annotation_drive_items)"""
    )
    assert await cursor.fetchone() == (0, 0)
