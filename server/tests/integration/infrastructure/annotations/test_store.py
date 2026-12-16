from copy import copy
from datetime import UTC, datetime

import pytest
from psycopg_pool import AsyncConnectionPool
from pydantic import ValidationError

from domain.models.annotations.payload import AnnotationPayload
from infrastructure.annotations.store import AnnotationStorePostgres
from serialization.annotations import annotation_payload_adapter


@pytest.mark.anyio
async def test_team_defaults_round_trip_with_editor_and_time(
    postgres_pool: AsyncConnectionPool,
) -> None:
    store = AnnotationStorePostgres(postgres_pool)
    payload = annotation_payload_adapter.validate_python(
        {
            "entities": [
                {
                    "kind": "project",
                    "source": "local",
                    "id": "project-1",
                    "project_name": "River restoration",
                    "project_id_manual": "river",
                    "metadata": [{"key": "status", "value": "proposed"}],
                },
                {
                    "kind": "contact_card",
                    "source": "local",
                    "id": "card-1",
                    "mail": "project@example.org",
                },
            ],
            "relations": [
                {
                    "kind": "contact_channel",
                    "information": {
                        "kind": "contact_card",
                        "source": "local",
                        "id": "card-1",
                    },
                    "contactable": {
                        "kind": "project",
                        "source": "local",
                        "id": "project-1",
                    },
                },
                {
                    "kind": "project_management",
                    "project": {
                        "kind": "project",
                        "source": "local",
                        "id": "project-1",
                    },
                    "person": {"kind": "person", "source": "graph", "id": "person-1"},
                },
            ],
        }
    )

    assert await store.get_team_defaults("group-1") is None
    before = datetime.now(UTC)
    await store.save_team_defaults("group-1", payload, edited_by="editor-1")
    saved = await AnnotationStorePostgres(postgres_pool).get_team_defaults("group-1")
    assert saved is not None
    assert saved.payload == payload
    assert saved.edited_by == "editor-1"
    assert before <= saved.edited_at <= datetime.now(UTC)
    assert await store.get_team_defaults("group-2") is None

    empty = AnnotationPayload()
    await store.save_team_defaults("group-1", empty, edited_by="editor-2")
    edited = await store.get_team_defaults("group-1")
    assert edited is not None
    assert edited.payload == empty
    assert edited.edited_by == "editor-2"
    assert edited.edited_at >= saved.edited_at


@pytest.mark.anyio
async def test_folder_and_file_annotations_are_independent_of_team_and_ingestion(
    postgres_pool: AsyncConnectionPool,
) -> None:
    store = AnnotationStorePostgres(postgres_pool)
    folder = annotation_payload_adapter.validate_python(
        {
            "entities": [
                {
                    "kind": "topic",
                    "source": "local",
                    "id": "topic",
                    "topic_name": "Water",
                }
            ]
        }
    )
    file = annotation_payload_adapter.validate_python(
        {
            "entities": [
                {
                    "kind": "document",
                    "source": "local",
                    "id": "document",
                    "title": "Field notes",
                }
            ]
        }
    )

    await store.save_drive_item_annotation(
        "drive-1", "folder", folder, edited_by="editor"
    )
    await store.save_drive_item_annotation("drive-1", "file", file, edited_by="editor")

    saved_folder = await store.get_drive_item_annotation("drive-1", "folder")
    saved_file = await store.get_drive_item_annotation("drive-1", "file")
    assert saved_folder is not None
    assert saved_folder.payload == folder
    assert saved_file is not None
    assert saved_file.payload == file
    assert saved_file.edited_by == "editor"
    assert await store.get_drive_item_annotation("drive-2", "file") is None
    assert await store.get_team_defaults("folder") is None


@pytest.mark.anyio
async def test_invalid_replacement_does_not_change_annotation(
    postgres_pool: AsyncConnectionPool,
) -> None:
    store = AnnotationStorePostgres(postgres_pool)
    payload = annotation_payload_adapter.validate_python(
        {
            "entities": [
                {"kind": "person", "source": "local", "id": "1", "given_name": "Ada"}
            ],
            "relations": [
                {
                    "kind": "employment",
                    "employee": {"kind": "person", "source": "local", "id": "1"},
                    "employer": {"kind": "organization", "source": "graph", "id": "2"},
                }
            ],
        }
    )
    await store.save_drive_item_annotation(
        "drive", "item", payload, edited_by="editor-1"
    )
    before = await store.get_drive_item_annotation("drive", "item")

    missing_local_target = copy(payload)
    object.__setattr__(missing_local_target, "entities", ())  # noqa: PLC2801 - simulate a payload bypassing the constructor
    with pytest.raises(
        ValidationError, match=r"employment\.employee must reference a local person"
    ):
        await store.save_drive_item_annotation(
            "drive", "item", missing_local_target, edited_by="editor-2"
        )

    assert await store.get_drive_item_annotation("drive", "item") == before
