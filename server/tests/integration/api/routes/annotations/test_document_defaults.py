from contextlib import closing
from copy import deepcopy
from typing import Any

import httpx
import pytest
from psycopg import AsyncConnection
from typedb.driver import TransactionType

from infrastructure.shared.typedb.client import TypeDbClient

pytestmark = [pytest.mark.anyio, pytest.mark.default_cassette("current_operator.yaml")]
DRIVE_URL = "/api/v1/documents/groups/group-1/drives/drive-1"
CHANNEL_URL = "/api/v1/documents/groups/group-1/drives/channel-drive"
DOCUMENT = {
    "kind": "document",
    "source": "local",
    "id": "document-default",
    "title": None,
    "metadata": [],
}
DOCUMENT_REFERENCE = {"kind": "document", "source": "local", "id": "document-default"}
EMPTY = {"entities": [], "relations": []}


def make_defaults(*relations: dict[str, Any]) -> dict[str, Any]:
    return {"entities": [DOCUMENT], "relations": list(relations)}


def make_project_material(project: str) -> dict[str, Any]:
    return {
        "kind": "project_material",
        "document": DOCUMENT_REFERENCE,
        "project": {"kind": "project", "source": "graph", "id": project},
        "metadata": [],
    }


def make_authoring(person: str) -> dict[str, Any]:
    return {
        "kind": "authoring",
        "document": DOCUMENT_REFERENCE,
        "person": {"kind": "person", "source": "graph", "id": person},
        "metadata": [],
    }


def make_topic_assignment(topic: str) -> dict[str, Any]:
    return {
        "kind": "topic_assignment",
        "subject": DOCUMENT_REFERENCE,
        "topic": {"kind": "topic", "source": "graph", "id": topic},
    }


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
async def test_defaults_are_shared_by_root_identity_with_revision_safe_updates_and_deletion(
    api_client: httpx.AsyncClient, postgres: AsyncConnection
) -> None:
    url = f"{DRIVE_URL}/document-defaults"
    root_url = f"{DRIVE_URL}/items/root-1/document-defaults"
    initial = await api_client.get(url)
    assert initial.status_code == 200
    assert initial.headers["Cache-Control"] == "no-store"
    assert initial.json() is None
    payload = make_defaults(make_project_material("project-research"))
    created = await api_client.put(url, json={"payload": payload, "edited_at": None})
    assert created.status_code == 200
    saved = created.json()
    assert saved["payload"] == payload
    assert saved["edited_by"] == "operator"
    assert (await api_client.get(root_url)).json() == saved
    stale_write = await api_client.put(url, json={"payload": EMPTY, "edited_at": None})
    assert stale_write.status_code == 409
    updated = await api_client.put(
        root_url, json={"payload": EMPTY, "edited_at": saved["edited_at"]}
    )
    assert updated.status_code == 200
    assert updated.json()["payload"] == EMPTY
    assert updated.json()["edited_at"] != saved["edited_at"]
    stale_delete = await api_client.delete(
        url, params={"edited_at": saved["edited_at"]}
    )
    assert stale_delete.status_code == 409
    assert (await api_client.get(url)).json() == updated.json()
    deleted = await api_client.delete(
        url, params={"edited_at": updated.json()["edited_at"]}
    )
    assert deleted.status_code == 204
    assert deleted.headers["Cache-Control"] == "no-store"
    assert (await api_client.get(url)).json() is None
    repeated = await api_client.delete(
        url, params={"edited_at": updated.json()["edited_at"]}
    )
    assert repeated.status_code == 204
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_document_defaults")
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
async def test_inheritance_uses_closest_ancestor_per_relation_kind_without_saving_files(
    api_client: httpx.AsyncClient, postgres: AsyncConnection
) -> None:
    root = make_defaults(
        make_project_material("root-project"),
        make_authoring("root-author"),
        make_topic_assignment("root-topic"),
    )
    folder = make_defaults(make_project_material("folder-project"))
    nested = make_defaults(make_topic_assignment("nested-topic"))
    revisions = {}
    for suffix, payload in [
        ("", root),
        ("/items/folder-1", folder),
        ("/items/nested-1", nested),
    ]:
        response = await api_client.put(
            f"{DRIVE_URL}{suffix}/document-defaults",
            json={"payload": payload, "edited_at": None},
        )
        assert response.status_code == 200
        revisions[suffix] = response.json()["edited_at"]
    response = await api_client.get(
        f"{DRIVE_URL}/items/file-1/inherited-document-defaults"
    )
    assert response.status_code == 200
    by_folder = {entry["folder_id"]: entry for entry in response.json()}
    assert set(by_folder) == {"root-1", "folder-1", "nested-1"}
    assert by_folder["root-1"]["folder_name"] == "Research Documents"
    assert by_folder["root-1"]["payload"]["relations"] == [
        make_authoring("root-author")
    ]
    assert by_folder["folder-1"]["payload"]["relations"] == [
        make_project_material("folder-project")
    ]
    assert by_folder["nested-1"]["payload"]["relations"] == [
        make_topic_assignment("nested-topic")
    ]
    deleted = await api_client.delete(
        f"{DRIVE_URL}/items/nested-1/document-defaults",
        params={"edited_at": revisions["/items/nested-1"]},
    )
    assert deleted.status_code == 204
    inherited_again = await api_client.get(
        f"{DRIVE_URL}/items/file-1/inherited-document-defaults"
    )
    assert inherited_again.status_code == 200
    remaining = {
        relation["kind"]: relation
        for entry in inherited_again.json()
        for relation in entry["payload"]["relations"]
    }
    assert remaining["topic_assignment"] == make_topic_assignment("root-topic")
    assert remaining["project_material"] == make_project_material("folder-project")
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_drive_items")
    assert await cursor.fetchone() == (0,)
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_publications")
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
async def test_defaults_allow_local_targets_without_publishing_them(
    api_client: httpx.AsyncClient, postgres: AsyncConnection
) -> None:
    payload = {
        "entities": [
            DOCUMENT,
            {
                "kind": "project",
                "source": "local",
                "id": "new-project",
                "project_name": "New research",
                "project_id_manual": None,
                "metadata": [],
            },
        ],
        "relations": [
            {
                **make_project_material("new-project"),
                "project": {"kind": "project", "source": "local", "id": "new-project"},
            }
        ],
    }
    response = await api_client.put(
        f"{DRIVE_URL}/items/folder-1/document-defaults",
        json={"payload": payload, "edited_at": None},
    )
    assert response.status_code == 200
    stored = response.json()["payload"]
    assert stored["relations"] == payload["relations"]
    assert stored["entities"][1]["project_name"] == "New research"
    assert stored["entities"][1]["default_entity_id"]
    inherited = await api_client.get(
        f"{DRIVE_URL}/items/file-1/inherited-document-defaults"
    )
    assert inherited.status_code == 200
    assert inherited.json()[0]["payload"] == stored
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_graph_facts")
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize(
    "invalid", ["missing-local-target", "document-title", "unsupported-relation"]
)
async def test_defaults_reject_incomplete_or_unrelated_annotation_data(
    api_client: httpx.AsyncClient, postgres: AsyncConnection, invalid: str
) -> None:
    payload = deepcopy(make_defaults(make_project_material("project-research")))
    if invalid == "missing-local-target":
        payload["relations"][0]["project"]["source"] = "local"
    elif invalid == "document-title":
        payload["entities"][0]["title"] = "A specific file title"
    else:
        payload = {
            "entities": [],
            "relations": [
                {
                    "kind": "employment",
                    "employee": {"kind": "person", "source": "graph", "id": "person"},
                    "employer": {
                        "kind": "organization",
                        "source": "graph",
                        "id": "org",
                    },
                    "job_title": None,
                }
            ],
        }
    response = await api_client.put(
        f"{DRIVE_URL}/document-defaults", json={"payload": payload, "edited_at": None}
    )
    assert response.status_code == 422
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_document_defaults")
    assert await cursor.fetchone() == (0,)


@pytest.mark.vcr(
    "annotation_document_defaults_channel.yaml", allow_playback_repeats=True
)
async def test_channel_defaults_apply_only_within_the_live_channel_root(
    api_client: httpx.AsyncClient,
) -> None:
    payload = make_defaults(make_project_material("channel-project"))
    saved = await api_client.put(
        f"{CHANNEL_URL}/document-defaults", json={"payload": payload, "edited_at": None}
    )
    assert saved.status_code == 200
    response = await api_client.get(
        f"{CHANNEL_URL}/items/channel-file/inherited-document-defaults"
    )
    assert response.status_code == 200
    assert response.json() == [
        {
            "folder_id": "channel-root",
            "folder_name": "Private Research",
            "payload": payload,
        }
    ]
    outside = await api_client.get(
        f"{CHANNEL_URL}/items/outside-file/inherited-document-defaults"
    )
    assert outside.status_code == 404
    outside_folder = await api_client.get(
        f"{CHANNEL_URL}/items/drive-root/document-defaults"
    )
    assert outside_folder.status_code == 404


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
async def test_file_cannot_be_used_as_a_defaults_scope(
    api_client: httpx.AsyncClient, method: str
) -> None:
    response = await api_client.request(
        method,
        f"{DRIVE_URL}/items/file-1/document-defaults",
        json={"payload": EMPTY, "edited_at": None} if method == "PUT" else None,
        params={"edited_at": "2026-01-01T00:00:00Z"} if method == "DELETE" else None,
    )
    assert response.status_code == 404


@pytest.mark.vcr("annotation_nonmember.yaml", allow_playback_repeats=True)
@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
async def test_defaults_require_current_group_membership(
    api_client: httpx.AsyncClient, method: str
) -> None:
    response = await api_client.request(
        method,
        f"{DRIVE_URL}/document-defaults",
        json={"payload": EMPTY, "edited_at": None} if method == "PUT" else None,
        params={"edited_at": "2026-01-01T00:00:00Z"} if method == "DELETE" else None,
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "metadata.group_not_accessible"


@pytest.mark.vcr("annotation_document_defaults_drive.yaml", allow_playback_repeats=True)
async def test_copying_one_template_to_two_documents_keeps_the_same_new_person(
    api_client: httpx.AsyncClient, postgres: AsyncConnection
) -> None:
    payload = {
        "entities": [
            DOCUMENT,
            {
                "kind": "person",
                "source": "local",
                "id": "new-author",
                "given_name": "Grace",
                "surname": "Researcher",
                "metadata": [],
            },
        ],
        "relations": [
            {
                **make_authoring("new-author"),
                "person": {"kind": "person", "source": "local", "id": "new-author"},
            }
        ],
    }
    saved = await api_client.put(
        f"{DRIVE_URL}/document-defaults",
        json={"payload": payload, "edited_at": None},
    )
    assert saved.status_code == 200
    for item_id in ["file-1", "file-2"]:
        inherited = await api_client.get(
            f"{DRIVE_URL}/items/{item_id}/inherited-document-defaults"
        )
        assert inherited.status_code == 200
        copied = inherited.json()[0]["payload"]
        published = await api_client.put(
            f"{DRIVE_URL}/items/{item_id}/annotation",
            json={"payload": copied, "edited_at": None},
        )
        assert published.status_code == 200
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.READ) as transaction,
    ):
        people = list(
            transaction.query(
                """match $person isa person, has given_name "Grace", has surname "Researcher",
                   has person_id $person_id; fetch { "person_id": $person_id };"""
            )
            .resolve()
            .as_concept_documents()
        )
        contributions = list(
            transaction.query(
                """match $person isa person, has given_name "Grace", has surname "Researcher";
                   $document isa document, has item_id $item_id;
                   (person: $person, document: $document) isa authoring;
                   fetch { "item_id": $item_id };"""
            )
            .resolve()
            .as_concept_documents()
        )
    assert len(people) == 1
    assert {row["item_id"] for row in contributions} == {"file-1", "file-2"}
    cursor = await postgres.execute("SELECT COUNT(*) FROM annotation_publications")
    assert await cursor.fetchone() == (2,)
