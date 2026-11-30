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
