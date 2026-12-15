import json
from contextlib import closing

import httpx
import pytest
from integration.api.routes.annotations.test_annotation_document_search import (
    document_search_graph,
)
from integration.api.routes.annotations.test_annotation_entity_search import (
    search_graph,
)
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

__all__ = ["document_search_graph", "search_graph"]

pytestmark = [pytest.mark.anyio]

RESOLVE_URL = "/api/v1/documents/groups/group-1/annotation-entities/resolve"


@pytest.mark.default_cassette("current_operator.yaml")
@pytest.mark.vcr("annotation_entity_membership.yaml")
@pytest.mark.parametrize(
    ("kind", "entity_id", "label"),
    [
        ("person", "person-1", "Ada Lovelace"),
        ("project", "project-1", "River survey"),
        ("topic", "Data + design", "Data + design"),
        ("organization", "department-1", "River lab"),
        ("contact_card", "card-person", "Ada Lovelace"),
    ],
)
async def test_resolve_returns_current_name_for_exact_graph_id(
    api_client: httpx.AsyncClient,
    search_graph: None,
    kind: str,
    entity_id: str,
    label: str,
) -> None:
    _ = search_graph
    response = await api_client.get(RESOLVE_URL, params={"kind": kind, "id": entity_id})

    assert response.status_code == 200
    assert response.json() == {
        "kind": kind,
        "source": "graph",
        "id": entity_id,
        "label": label,
    }


@pytest.mark.default_cassette("current_operator.yaml")
@pytest.mark.vcr("annotation_entity_membership.yaml")
async def test_resolve_requires_current_group_membership(
    api_client: httpx.AsyncClient,
) -> None:
    response = await api_client.get(
        "/api/v1/documents/groups/another-group/annotation-entities/resolve",
        params={"kind": "project", "id": "project-1"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "metadata.group_not_accessible"


@pytest.mark.parametrize("entity_id", ["person", "Ada Lovelace", "missing-person"])
async def test_standalone_resolve_uses_exact_ids_without_graph_calls(
    api_client: httpx.AsyncClient, search_graph: None, entity_id: str
) -> None:
    _ = search_graph
    response = await api_client.get(
        "/api/v1/annotations/entities/resolve",
        params={"kind": "person", "id": entity_id},
    )

    assert response.status_code == 200
    assert response.json() is None


async def test_standalone_resolve_refreshes_a_renamed_entity_without_graph_calls(
    api_client: httpx.AsyncClient, search_graph: None
) -> None:
    _ = search_graph
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            'match $project isa project, has project_id "project-1", has project_name $old; '
            'delete has $old of $project; insert $project has project_name "Updated river survey";',
        )
        transaction.commit()

    response = await api_client.get(
        "/api/v1/annotations/entities/resolve",
        params={"kind": "project", "id": "project-1"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "kind": "project",
        "source": "graph",
        "id": "project-1",
        "label": "Updated river survey",
    }


@pytest.mark.default_cassette("current_operator.yaml")
@pytest.mark.parametrize(
    ("drive_id", "item_id", "label"),
    [
        pytest.param(
            "channel-drive",
            "allowed",
            "C Research notes.pdf",
            marks=pytest.mark.vcr("annotation_document_resolve_allowed.yaml"),
        ),
        pytest.param(
            "channel-drive",
            "revoked",
            None,
            marks=pytest.mark.vcr("annotation_document_resolve_revoked.yaml"),
        ),
        pytest.param(
            "channel-drive",
            "outside-root",
            None,
            marks=pytest.mark.vcr("annotation_document_resolve_outside_root.yaml"),
        ),
        pytest.param(
            "unlisted-drive",
            "private",
            None,
            marks=pytest.mark.vcr("annotation_document_resolve_unlisted.yaml"),
        ),
        pytest.param(
            "channel-drive",
            "missing",
            None,
            marks=pytest.mark.vcr("annotation_document_resolve_unlisted.yaml"),
        ),
    ],
)
async def test_document_resolve_checks_live_access_before_returning_label(
    api_client: httpx.AsyncClient,
    document_search_graph: None,
    vcr: Cassette,
    drive_id: str,
    item_id: str,
    label: str | None,
) -> None:
    _ = document_search_graph
    entity_id = json.dumps([drive_id, item_id], separators=(",", ":"))
    response = await api_client.get(
        RESOLVE_URL, params={"kind": "document", "id": entity_id}
    )
    assert vcr.all_played

    assert response.status_code == 200
    if label is None:
        assert response.json() is None
    else:
        assert response.json() == {
            "kind": "document",
            "source": "graph",
            "id": entity_id,
            "label": label,
        }
