"""Download selected document bytes from Microsoft Graph."""

from typing import cast, override
from urllib.parse import quote

import httpx
from httpx import Response
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, Field

from domain.exceptions.metadata_ingest_errors import MetadataSourceError
from domain.models.documents.content_preparation import SourceFile
from domain.ports.documents.document_content_source import DocumentContentSource
from infrastructure.shared.msgraph import raise_for_graph_error


class GraphContentVersion(BaseModel):
    c_tag: str | None = Field(default=None, alias="cTag")


class DocumentContentSourceMsGraph(DocumentContentSource):
    """Fetch bytes using the caller's configured Microsoft Graph client."""

    def __init__(self, client: GraphServiceClient) -> None:
        self._client: GraphServiceClient = client
        self._http: httpx.AsyncClient = httpx.AsyncClient(follow_redirects=True)

    @override
    async def get_content_version(self, drive_id: str, item_id: str) -> str | None:
        url = (
            "https://graph.microsoft.com/v1.0/drives/"
            f"{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}?$select=cTag"
        )
        response = (
            await self._client.drives.by_drive_id(drive_id)
            .items.by_drive_item_id(item_id)
            .with_url(url)
            .get(
                request_configuration=RequestConfiguration(
                    options=[ResponseHandlerOption(NativeResponseHandler())]
                )
            )
        )
        if response is None:
            return None
        if not isinstance(response, Response):
            return response.c_tag
        graph_response = cast(Response, response)
        raise_for_graph_error(
            graph_response, "Graph rejected the document version check"
        )
        return GraphContentVersion.model_validate_json(graph_response.content).c_tag

    @override
    async def download(
        self, principal_id: str, drive_id: str, item_id: str, filename: str
    ) -> SourceFile:
        _ = principal_id
        url = (
            "https://graph.microsoft.com/v1.0/drives/"
            f"{quote(drive_id, safe='')}/items/{quote(item_id, safe='')}/content"
        )
        response = (
            await self._client.drives.by_drive_id(drive_id)
            .items.by_drive_item_id(item_id)
            .content.with_url(url)
            .get(
                request_configuration=RequestConfiguration(
                    options=[ResponseHandlerOption(NativeResponseHandler())]
                )
            )
        )
        if response is None:
            raise ValueError("Graph returned no document content")
        if not isinstance(response, Response):
            return SourceFile(filename, response)
        if response.status_code >= 400:
            raise_for_graph_error(response, "Graph rejected the document download")
        if response.is_redirect:
            location = cast(str | None, response.headers.get("location"))
            if not location:
                raise MetadataSourceError(
                    502, "Graph download response had no location"
                )
            content_response = await self._http.get(location)
            _ = content_response.raise_for_status()
            response = content_response
        return SourceFile(
            filename=filename,
            content=response.content,
            content_type=cast(str | None, response.headers.get("content-type")),
        )

    @override
    async def aclose(self) -> None:
        await self._http.aclose()
