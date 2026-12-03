from collections.abc import AsyncIterator

import httpx
import pytest
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from msgraph.graph_request_adapter import GraphRequestAdapter
from msgraph.graph_service_client import GraphServiceClient
from vcr.cassette import Cassette

from domain.exceptions.metadata_ingest_errors import MetadataSourceError
from domain.models.documents.metadata_selection import MetadataSelection
from domain.ports.documents.group_drive_source import GroupDriveLocation, UserGroup
from infrastructure.documents.document_source import DocumentSourceMsGraph


@pytest.fixture
def graph_requests() -> list[httpx.Request]:
    return []


@pytest.fixture
async def graph_client(
    graph_requests: list[httpx.Request],
) -> AsyncIterator[GraphServiceClient]:
    async def deny_graph_request(request: httpx.Request) -> httpx.Response:
        pytest.fail(
            f"Unexpected outbound Graph request: {request.method} {request.url}"
        )

    async def capture_graph_request(request: httpx.Request) -> None:
        graph_requests.append(request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(deny_graph_request),
        event_hooks={"request": [capture_graph_request]},
    ) as http_client:
        adapter = GraphRequestAdapter(
            AnonymousAuthenticationProvider(), client=http_client
        )
        adapter.base_url = "https://graph.microsoft.com/v1.0"
        yield GraphServiceClient(request_adapter=adapter)


@pytest.fixture
async def document_source(
    graph_client: GraphServiceClient,
) -> AsyncIterator[DocumentSourceMsGraph]:
    source = DocumentSourceMsGraph(graph_client)
    try:
        yield source
    finally:
        await source.aclose()


@pytest.mark.anyio
@pytest.mark.vcr("document_group_membership.yaml")
async def test_group_source_maps_user_membership(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    groups = [group async for group in document_source.stream_user_groups("user-1")]

    assert groups == [UserGroup("group-1", "Redacted Research Group")]
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/users/user-1/memberOf"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_group_membership_forbidden.yaml")
async def test_group_source_propagates_graph_access_error(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    with pytest.raises(MetadataSourceError) as error:
        _ = [group async for group in document_source.stream_user_groups("user-1")]

    assert error.value.status_code == 403
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/users/user-1/memberOf"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_group_drive_locations.yaml")
async def test_group_source_discovers_scannable_sharepoint_drive(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    locations = [
        location
        async for location in document_source.stream_group_drive_locations("group-1")
    ]

    assert locations == [GroupDriveLocation("drive-1", name="Research Documents")]
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/groups/group-1/drives",
        "/v1.0/drives/drive-1/root/delta",
        "/v1.0/teams/group-1/channels",
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_metadata_baseline.yaml")
async def test_metadata_source_maps_baseline_files_and_delta_cursor(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    scan = await document_source.scan_metadata(
        "drive-1", MetadataSelection((), ()), "root", None
    )

    assert scan.baseline is True
    assert scan.delta_link == (
        "https://graph.microsoft.com/v1.0/drives/drive-1/root/delta"
        "?$deltatoken=sanitized-cursor"
    )
    assert scan.deleted_item_ids == ()
    assert len(scan.documents) == 1
    document = scan.documents[0]
    assert document.id.id == ("drive-1", "item-1")
    assert document.file_metadata.name == "report.docx"
    assert document.file_metadata.mime_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert document.file_metadata.size_bytes == 42
    assert document.file_metadata.content_version.version == "c-tag-1"
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/drives/drive-1/root/delta"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_metadata_forbidden.yaml")
async def test_metadata_source_propagates_delta_error(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    selection = MetadataSelection((), ())
    with pytest.raises(MetadataSourceError) as error:
        await document_source.scan_metadata("drive-1", selection, "root", None)

    assert error.value.status_code == 403
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/drives/drive-1/root/delta"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_content_redirect.yaml")
async def test_content_source_follows_graph_download_redirect(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    file = await document_source.download("user-1", "drive-1", "item-1", "report.docx")

    assert file.filename == "report.docx"
    assert file.content == b"redacted document bytes"
    assert file.content_type == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/drives/drive-1/items/item-1/content"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_content_forbidden.yaml")
async def test_content_source_propagates_graph_download_error(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    with pytest.raises(MetadataSourceError) as error:
        await document_source.download("user-1", "drive-1", "item-1", "report.docx")

    assert error.value.status_code == 403
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/drives/drive-1/items/item-1/content"
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_metadata_empty_delta.yaml")
async def test_path_capture_reuses_empty_root_delta_cursor(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    scan = await document_source.scan_metadata(
        "drive-1",
        MetadataSelection((), ()),
        "root",
        "https://graph.microsoft.com/v1.0/drives/drive-1/root/delta?$deltatoken=previous-cursor",
        capture_relative_paths=True,
    )
    assert scan.baseline is False
    assert scan.documents == ()
    assert scan.deleted_item_ids == ()
    assert scan.delta_link.endswith("?$deltatoken=next-cursor")
    assert [request.url.path for request in graph_requests] == [
        "/v1.0/drives/drive-1/root",
        "/v1.0/drives/drive-1/root/delta",
    ]
    assert vcr.all_played


@pytest.mark.anyio
@pytest.mark.vcr("document_content_version.yaml")
async def test_content_version_check_selects_only_current_ctag(
    document_source: DocumentSourceMsGraph,
    graph_requests: list[httpx.Request],
    vcr: Cassette,
) -> None:
    version = await document_source.get_content_version("drive-1", "item-1")
    assert version == "content-v1"
    assert len(graph_requests) == 1
    assert graph_requests[0].method == "GET"
    assert graph_requests[0].url.path == "/v1.0/drives/drive-1/items/item-1"
    assert dict(graph_requests[0].url.params) == {"$select": "cTag"}
    assert vcr.all_played
