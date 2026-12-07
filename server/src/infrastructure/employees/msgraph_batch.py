"""Fetch employee profiles in read-only Microsoft Graph JSON batches."""

import json
from collections.abc import AsyncIterator
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import ClassVar, cast
from urllib.parse import quote, urlencode

import anyio
from httpx import Headers, HTTPStatusError, RemoteProtocolError, Response
from kiota_abstractions.method import Method
from kiota_abstractions.native_response_handler import NativeResponseHandler
from kiota_abstractions.request_information import RequestInformation
from kiota_http.middleware.options import ResponseHandlerOption
from msgraph.generated.models.user import User
from msgraph.graph_service_client import GraphServiceClient
from pydantic import BaseModel, ConfigDict, Field

from domain.models.employee import Employee
from domain.ports.employees.source import EmployeeSyncActivity, EmployeeSyncPhase
from infrastructure.employees.msgraph_profile import (
    GRAPH_EMPLOYEE_PROFILE_FIELDS,
    GraphEmployeeProfile,
    parse_employee_profile,
)

GRAPH_RETRY_STATUSES = frozenset({429, 503, 504})


class GraphProfileBatchPacer:
    def __init__(self, interval_seconds: float) -> None:
        self._interval_seconds = interval_seconds
        self._next_request_at: float | None = None
        self._lock = anyio.Lock()

    def get_request_deadline(self, delay_seconds: float) -> float:
        earliest = anyio.current_time() + delay_seconds
        return max(earliest, self._next_request_at or earliest)

    async def wait_for_request_slot(self) -> None:
        async with self._lock:
            if self._next_request_at is not None:
                await anyio.sleep_until(self._next_request_at)
            self._next_request_at = anyio.current_time() + self._interval_seconds


class GraphEmployeeBatchItem(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    id: str
    status: int
    headers: dict[str, str] = Field(default_factory=dict)
    body: object = None


class GraphEmployeeBatchResponse(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True)

    responses: list[GraphEmployeeBatchItem]


def _retry_delay_seconds(headers: Headers, retry: int) -> float:
    retry_after = headers.get("Retry-After")
    if retry_after is not None:
        try:
            return max(0, int(retry_after))
        except ValueError:
            try:
                date = parsedate_to_datetime(retry_after)
                delay = date - datetime.now(date.tzinfo)
                return max(0.0, delay.total_seconds())
            except ValueError:
                pass
    return float(2**retry)


async def _post_profile_batch(
    client: GraphServiceClient,
    member_ids: dict[str, str],
    pacer: GraphProfileBatchPacer,
) -> GraphEmployeeBatchResponse:
    query = urlencode({"$select": ",".join(GRAPH_EMPLOYEE_PROFILE_FIELDS)})
    payload = {
        "requests": [
            {
                "id": request_id,
                "method": "GET",
                "url": f"/users/{quote(member_id, safe='')}?{query}",
            }
            for request_id, member_id in member_ids.items()
        ]
    }
    adapter = client.request_adapter
    request = RequestInformation(Method.POST)
    request.url = f"{adapter.base_url.rstrip('/')}/$batch"
    request.headers.add("Accept", "application/json")
    request.headers.add("Content-Type", "application/json")
    request.content = json.dumps(payload).encode()
    request.add_request_options([ResponseHandlerOption(NativeResponseHandler())])
    await pacer.wait_for_request_slot()
    native_response = cast(Response | None, await adapter.send_async(request, User, {}))
    if native_response is None:
        raise ValueError("Graph returned no employee batch response")
    native_response.raise_for_status()
    return GraphEmployeeBatchResponse.model_validate_json(native_response.content)


async def _stream_profile_batch_attempt(
    client: GraphServiceClient, pending: dict[str, str], pacer: GraphProfileBatchPacer
) -> AsyncIterator[dict[str, GraphEmployeeBatchItem] | EmployeeSyncActivity]:
    yield EmployeeSyncActivity(
        EmployeeSyncPhase.FETCHING_PROFILES, batch_size=len(pending)
    )
    try:
        try:
            batch = await _post_profile_batch(client, pending, pacer)
        except RemoteProtocolError:
            # Every subrequest is a GET, so replaying the POST is safe after a disconnect.
            yield EmployeeSyncActivity(
                EmployeeSyncPhase.RETRYING_PROFILES,
                batch_size=len(pending),
                retry_delay_seconds=0,
                reason="remote_protocol_error",
                retry_deadline_seconds=pacer.get_request_deadline(0),
            )
            batch = await _post_profile_batch(client, pending, pacer)
    except HTTPStatusError as exc:
        yield EmployeeSyncActivity(
            EmployeeSyncPhase.PROFILE_FAILED, http_statuses=(exc.response.status_code,)
        )
        raise
    responses = {item.id: item for item in batch.responses}
    if responses.keys() != pending.keys() or len(responses) != len(batch.responses):
        raise ValueError("Graph batch response IDs do not match the request IDs")
    yield responses


async def stream_employee_profile_batch(
    client: GraphServiceClient,
    employee_ids: tuple[str, ...],
    pacer: GraphProfileBatchPacer,
    *,
    profile_retries: int,
) -> AsyncIterator[Employee | EmployeeSyncActivity]:
    requested = {
        str(index): member_id for index, member_id in enumerate(employee_ids, 1)
    }
    pending = requested
    results: dict[str, GraphEmployeeBatchItem] = {}
    for retry in range(profile_retries + 1):
        responses: dict[str, GraphEmployeeBatchItem] = {}
        async for update in _stream_profile_batch_attempt(client, pending, pacer):
            if isinstance(update, EmployeeSyncActivity):
                yield update
            else:
                responses = update
        results.update(responses)
        pending = {
            request_id: member_id
            for request_id, member_id in pending.items()
            if responses[request_id].status in GRAPH_RETRY_STATUSES
        }
        if not pending or retry == profile_retries:
            break
        delay = max(
            _retry_delay_seconds(Headers(responses[item].headers), retry)
            for item in pending
        )
        retry_deadline = pacer.get_request_deadline(delay)
        yield EmployeeSyncActivity(
            EmployeeSyncPhase.RETRYING_PROFILES,
            batch_size=len(pending),
            retry_attempt=retry + 1,
            retry_delay_seconds=delay,
            http_statuses=tuple(sorted({responses[item].status for item in pending})),
            reason="retryable_http_status",
            retry_deadline_seconds=retry_deadline,
        )
        await anyio.sleep_until(retry_deadline)

    for request_id, member_id in requested.items():
        response = results[request_id]
        if response.status != 200:
            yield EmployeeSyncActivity(
                EmployeeSyncPhase.PROFILE_FAILED, http_statuses=(response.status,)
            )
            raise ValueError(
                f"Graph employee profile subrequest returned HTTP {response.status}"
            )
        yield parse_employee_profile(
            GraphEmployeeProfile.model_validate(response.body), member_id
        )
