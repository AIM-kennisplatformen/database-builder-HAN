import json
from contextlib import closing
from datetime import datetime
from uuid import uuid4

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import TransactionType

from domain.models.documents.content_preparation import IngestedDocument
from infrastructure.documents.vector_store.typedb import TypeDbIngestedDocumentStore
from infrastructure.shared.typedb.client import TypeDbClient

pytestmark = [pytest.mark.anyio, pytest.mark.default_cassette("current_operator.yaml")]
GROUP_URL = "/api/v1/documents/groups/group-1/project-annotation"
FILE_URL = "/api/v1/documents/groups/group-1/drives/channel-drive/items/item-1/project-annotation"
DOCUMENT_ID = json.dumps(["channel-drive", "item-1"], separators=(",", ":"))


def _read_graph(query: str) -> list[dict[str, object]]:
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        return list(transaction.query(query).resolve().as_concept_documents())


@pytest.fixture
async def project_ids(api_client: httpx.AsyncClient) -> tuple[str, str]:
    for name in ("Default project", "Override project"):
        response = await api_client.put(
            f"/api/v1/annotations/{uuid4()}",
            json={
                "name": name,
                "payload": {
                    "entities": [
                        {
                            "kind": "project",
                            "source": "local",
                            "id": "project",
                            "project_name": name,
                            "project_id_manual": None,
                            "metadata": [],
                        }
                    ],
                    "relations": [],
                },
                "edited_at": None,
            },
        )
        assert response.status_code == 200
    rows = _read_graph(
        "match $project isa project, has project_name $name, has project_id $id; "
        'fetch { "name": $name, "id": $id };'
    )
    by_name = {row["name"]: str(row["id"]) for row in rows}
    return by_name["Default project"], by_name["Override project"]


async def _read_effective_project(api_client: httpx.AsyncClient) -> object:
    response = await api_client.get(FILE_URL, params={"effective": "true"})
    assert response.status_code == 200
    return response.json()


@pytest.mark.vcr("annotation_item_file.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize("mode", ["inherit", "override", "exclude"])
async def test_ingestion_preserves_default_and_file_rules_on_reprocessing(
    api_client: httpx.AsyncClient,
    project_ids: tuple[str, str],
    ingested_document_store: TypeDbIngestedDocumentStore,
    postgres: AsyncConnection,
    mode: str,
) -> None:
    default_id, override_id = project_ids
    saved = await api_client.put(
        GROUP_URL, json={"project_id": default_id, "edited_at": None}
    )
    assert saved.status_code == 200
    assert await _read_effective_project(api_client) == saved.json()
    document = IngestedDocument(
        drive_id="channel-drive",
        item_id="item-1",
        title="Processed research file",
        generation_id=str(uuid4()),
        chunks=(),
    )
    await ingested_document_store.mark_ingested(document)
    assert await _read_effective_project(api_client) == saved.json()
    file_rule = None
    if mode != "inherit":
        body: dict[str, object] = {"mode": mode, "edited_at": None}
        if mode == "override":
            body["project_id"] = override_id
        response = await api_client.put(FILE_URL, json=body)
        assert response.status_code == 200
        file_rule = response.json()
    expected = saved.json() if mode == "inherit" else file_rule
    assert await _read_effective_project(api_client) == expected
    for _ in range(2):
        await ingested_document_store.mark_ingested(document)
        assert await _read_effective_project(api_client) == expected
    assert (await api_client.get(FILE_URL)).json() == file_rule
    assert _read_graph(
        "match $document isa document, has document_id "
        + json.dumps(DOCUMENT_ID)
        + '; fetch { "id": $document.document_id };'
    ) == [{"id": DOCUMENT_ID}]
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_project_links")
    assert await cursor.fetchone() == (1 if mode == "inherit" else 2,)


@pytest.mark.vcr("annotation_item_file.yaml", allow_playback_repeats=True)
async def test_file_metadata_records_authenticated_author_and_edit_timestamp(
    api_client: httpx.AsyncClient, project_ids: tuple[str, str]
) -> None:
    url = FILE_URL.removesuffix("project-annotation") + "annotation"
    metadata = [{"key": "context", "value": "Research"}]
    payload = {
        "entities": [
            {
                "kind": "project",
                "source": "graph",
                "id": project_ids[0],
                "metadata": metadata,
            }
        ],
        "relations": [],
    }
    query = (
        'match $link isa account_link_microsoft, has external_id_microsoft "operator", '
        "links (microsoft_subject: $person); "
        "$project isa project, has project_id " + json.dumps(project_ids[0]) + "; "
        "$metadata isa annotated_metadata, links (subject: $project, annotater: $person), "
        'has metadata_key "context", has metadata_value "Research", '
        'has edited_at $edited_at; fetch { "edited_at": $edited_at };'
    )
    created = await api_client.put(url, json={"payload": payload, "edited_at": None})
    assert created.status_code == 200
    created_at = datetime.fromisoformat(created.json()["edited_at"])
    assert [
        datetime.fromisoformat(str(row["edited_at"])) for row in _read_graph(query)
    ] == [created_at]

    metadata.append({"key": "phase", "value": "Review"})
    updated = await api_client.put(
        url, json={"payload": payload, "edited_at": created.json()["edited_at"]}
    )
    assert updated.status_code == 200
    updated_at = datetime.fromisoformat(updated.json()["edited_at"])
    assert updated_at > created_at
    assert [
        datetime.fromisoformat(str(row["edited_at"])) for row in _read_graph(query)
    ] == [updated_at]


@pytest.mark.vcr("annotation_item_file.yaml", allow_playback_repeats=True)
async def test_project_default_override_exclusion_and_restore_preserve_provenance(
    api_client: httpx.AsyncClient,
    project_ids: tuple[str, str],
    postgres: AsyncConnection,
) -> None:
    default_id, override_id = project_ids
    for url in (GROUP_URL, FILE_URL):
        response = await api_client.get(url)
        assert response.status_code == 200
        assert response.json() is None
    assert await _read_effective_project(api_client) is None
    default = await api_client.put(
        GROUP_URL, json={"project_id": default_id, "edited_at": None}
    )
    assert default.status_code == 200
    assert default.json()["mode"] == "default"
    assert default.json()["project_id"] == default_id
    assert datetime.fromisoformat(default.json()["edited_at"]).tzinfo is not None
    assert (await api_client.get(GROUP_URL)).json() == default.json()
    assert (await api_client.get(FILE_URL)).json() is None
    assert await _read_effective_project(api_client) == default.json()
    override = await api_client.put(
        FILE_URL,
        json={"mode": "override", "project_id": override_id, "edited_at": None},
    )
    assert override.status_code == 200
    assert override.json()["mode"] == "override"
    assert override.json()["project_id"] == override_id
    assert (await api_client.get(FILE_URL)).json() == override.json()
    assert await _read_effective_project(api_client) == override.json()
    cursor = await postgres.execute(
        "SELECT edited_by, edited_at FROM annotation_project_links WHERE drive_id = %s AND item_id = %s",
        ("channel-drive", "item-1"),
    )
    assert await cursor.fetchall() == [
        ("operator", datetime.fromisoformat(override.json()["edited_at"]))
    ]
    excluded = await api_client.put(
        FILE_URL, json={"mode": "exclude", "edited_at": override.json()["edited_at"]}
    )
    assert excluded.status_code == 200
    assert excluded.json()["mode"] == "exclude"
    assert excluded.json()["project_id"] is None
    assert await _read_effective_project(api_client) == excluded.json()
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_project_links")
    assert await cursor.fetchone() == (2,)
    restored = await api_client.put(
        FILE_URL, json={"mode": "inherit", "edited_at": excluded.json()["edited_at"]}
    )
    assert restored.status_code == 200
    assert restored.json() is None
    assert (await api_client.get(FILE_URL)).json() is None
    assert await _read_effective_project(api_client) == default.json()
    cleared = await api_client.put(
        GROUP_URL, json={"project_id": None, "edited_at": default.json()["edited_at"]}
    )
    assert cleared.status_code == 200
    assert cleared.json() is None
    assert (await api_client.get(GROUP_URL)).json() is None
    assert await _read_effective_project(api_client) is None
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_project_links")
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr("annotation_item_file.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize("url", [GROUP_URL, FILE_URL])
async def test_project_annotations_reject_stale_replacements_and_clears(
    api_client: httpx.AsyncClient,
    project_ids: tuple[str, str],
    postgres: AsyncConnection,
    url: str,
) -> None:
    first_id, second_id = project_ids
    mode = {} if url == GROUP_URL else {"mode": "override"}
    saved = await api_client.put(
        url, json={**mode, "project_id": first_id, "edited_at": None}
    )
    assert saved.status_code == 200
    stale = await api_client.put(
        url, json={**mode, "project_id": second_id, "edited_at": None}
    )
    assert stale.status_code == 409
    updated = await api_client.put(
        url,
        json={**mode, "project_id": second_id, "edited_at": saved.json()["edited_at"]},
    )
    assert updated.status_code == 200
    assert updated.json()["edited_at"] != saved.json()["edited_at"]
    clear = {"project_id": None} if url == GROUP_URL else {"mode": "inherit"}
    rejected = await api_client.put(
        url, json={**clear, "edited_at": saved.json()["edited_at"]}
    )
    assert rejected.status_code == 409
    assert (await api_client.get(url)).json() == updated.json()
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_project_links")
    assert await cursor.fetchone() == (1,)


@pytest.mark.parametrize("method", ["GET", "GET-effective", "PUT"])
@pytest.mark.parametrize(
    ("url", "error_code"),
    [
        pytest.param(
            GROUP_URL,
            "metadata.group_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_nonmember.yaml", allow_playback_repeats=True
            ),
        ),
        pytest.param(
            FILE_URL,
            "metadata.group_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_nonmember.yaml", allow_playback_repeats=True
            ),
        ),
        pytest.param(
            FILE_URL.replace("channel-drive", "unlisted-drive"),
            "metadata.drive_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_missing_drive.yaml", allow_playback_repeats=True
            ),
        ),
        pytest.param(
            FILE_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_outside_root.yaml", allow_playback_repeats=True
            ),
        ),
        pytest.param(
            FILE_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_foreign_parent.yaml", allow_playback_repeats=True
            ),
        ),
        pytest.param(
            FILE_URL,
            "annotation.item_not_accessible",
            marks=pytest.mark.vcr(
                "annotation_revoked.yaml", allow_playback_repeats=True
            ),
        ),
    ],
)
async def test_project_annotations_require_current_group_and_file_access(
    api_client: httpx.AsyncClient, method: str, url: str, error_code: str
) -> None:
    body = (
        {"project_id": None, "edited_at": None}
        if url == GROUP_URL
        else {"mode": "inherit", "edited_at": None}
    )
    response = await api_client.request(
        method.removesuffix("-effective"),
        url,
        params={"effective": "true"} if method == "GET-effective" else None,
        json=body if method == "PUT" else None,
    )
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["error"]["code"] == error_code
    assert "Private Graph details" not in response.text


@pytest.mark.vcr("annotation_item_file.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize(
    "body",
    [
        {"mode": "override", "edited_at": None},
        {"mode": "override", "project_id": None, "edited_at": None},
        {"mode": "exclude", "project_id": "project", "edited_at": None},
        {"mode": "inherit", "project_id": "project", "edited_at": None},
        {"mode": "default", "project_id": "project", "edited_at": None},
    ],
)
async def test_file_project_annotation_rejects_invalid_modes_and_project_targets(
    api_client: httpx.AsyncClient, postgres: AsyncConnection, body: dict[str, object]
) -> None:
    response = await api_client.put(FILE_URL, json=body)
    assert response.status_code == 422
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_project_links")
    assert await cursor.fetchone() == (0,)
