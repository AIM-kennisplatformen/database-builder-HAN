import httpx
import pytest
from vcr.cassette import Cassette

pytestmark = pytest.mark.default_cassette("current_operator.yaml")


@pytest.mark.anyio
@pytest.mark.vcr("document_drives_discovery.yaml")
async def test_drive_discovery_projects_accessible_membership_drives(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    response = await api_client.get("/api/v1/documents/groups/drives")
    assert response.status_code == 200
    assert response.json() == [
        {
            "group_id": "group-1",
            "group_name": "Sanitized Research Group",
            "drives": [{"drive_id": "drive-1", "name": "Research Documents"}],
        }
    ]

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_drive_children.yaml")
async def test_drive_children_follow_pages_inside_the_channel_root(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    response = await api_client.get(
        "/api/v1/documents/groups/group-1/drives/channel-drive/children",
        params={"folder_path": "Research & Design"},
    )

    assert response.status_code == 200
    assert response.json() == [
        {"item_id": "folder-1", "name": "Drafts", "kind": "folder"},
        {"item_id": "file-1", "name": "Brief.pdf", "kind": "file"},
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_drives_discovery.yaml")
@pytest.mark.parametrize(
    ("group_id", "drive_id", "error_code"),
    [
        ("not-a-membership", "drive-1", "metadata.group_not_accessible"),
        ("group-1", "unlisted-drive", "metadata.drive_not_accessible"),
    ],
)
async def test_drive_children_reject_unavailable_groups_and_drives(
    api_client: httpx.AsyncClient,
    group_id: str,
    drive_id: str,
    error_code: str,
) -> None:
    response = await api_client.get(
        f"/api/v1/documents/groups/{group_id}/drives/{drive_id}/children"
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == error_code


@pytest.mark.anyio
@pytest.mark.vcr
@pytest.mark.parametrize(
    "folder_path", ["../Sibling", "/Root", "A//B", "A\\..", "A:/B"]
)
async def test_drive_children_reject_non_relative_folder_paths(
    api_client: httpx.AsyncClient, folder_path: str
) -> None:
    response = await api_client.get(
        "/api/v1/documents/groups/group-1/drives/drive-1/children",
        params={"folder_path": folder_path},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "metadata.invalid_selection"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "http_status",
    [
        pytest.param(403, marks=pytest.mark.vcr("document_drives_forbidden.yaml")),
        pytest.param(404, marks=pytest.mark.vcr("document_drives_not_found.yaml")),
        pytest.param(503, marks=pytest.mark.vcr("document_drives_throttled.yaml")),
        pytest.param(502, marks=pytest.mark.vcr("document_drives_server_error.yaml")),
    ],
    ids=["forbidden", "not-found", "throttled", "server-error"],
)
async def test_drive_discovery_maps_graph_failures_to_safe_http_errors(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
    http_status: int,
) -> None:
    response = await api_client.get("/api/v1/documents/groups/drives")
    assert response.status_code == http_status
    assert response.json() == {
        "error": {
            "code": "metadata.source_error",
            "http_status": http_status,
            "detail": "Metadata source request failed",
        }
    }

    assert "private-graph-detail" not in response.text

    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_drives_malformed.yaml")
async def test_drive_discovery_hides_unexpected_graph_response_details(
    api_client: httpx.AsyncClient,
    vcr: Cassette,
) -> None:
    response = await api_client.get("/api/v1/documents/groups/drives")
    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "http_status": 500,
            "detail": "The operation failed",
        }
    }
    assert "private-graph-detail" not in response.text

    assert vcr.all_played
