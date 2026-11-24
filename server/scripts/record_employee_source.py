"""Capture a bounded Microsoft Graph employee-source cassette."""

from __future__ import annotations

import argparse
import asyncio
import os
import stat
import sys
from pathlib import Path
from typing import cast

import vcr  # pyright: ignore[reportMissingTypeStubs]
from azure.identity import InteractiveBrowserCredential
from msgraph.graph_service_client import GraphServiceClient
from vcr.record_mode import RecordMode  # pyright: ignore[reportMissingTypeStubs]

SERVER_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR / "src"))

from config import config
from infrastructure.msgraph.employee_source import EmployeeSourceMsGraph


def _positive_limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("limit must be a positive integer") from exc
    if limit < 1:
        raise argparse.ArgumentTypeError("limit must be a positive integer")
    return limit


def _private_output_path(value: Path) -> Path:
    output = value.expanduser().resolve()
    parent = output.parent
    if not output.is_relative_to(Path("/tmp")):
        raise ValueError("output must be under /tmp")
    if not parent.is_dir():
        raise ValueError("output parent directory must already exist")
    if stat.S_IMODE(parent.stat().st_mode) & 0o077:
        raise ValueError("output parent directory must have private permissions (0700)")
    if output.exists():
        raise ValueError("refusing to overwrite an existing cassette")
    return output


def _filter_response_headers(response: dict[str, object]) -> dict[str, object]:
    headers = response.get("headers", {})
    if not isinstance(headers, dict):
        raise TypeError("Graph response headers must be a mapping")
    raw_headers = cast(dict[object, object], headers)
    safe_headers: dict[str, object] = {}
    for key, value in raw_headers.items():
        if not isinstance(key, str):
            raise TypeError("Graph response header names must be strings")
        if key.lower() == "content-type":
            safe_headers[key] = value
    response["headers"] = safe_headers
    return response


async def _capture(limit: int) -> None:
    credential = InteractiveBrowserCredential(
        tenant_id=config.graph.tenant_id,
        client_id=config.graph.client_id,
        redirect_uri=config.graph.redirect_uri,
    )
    try:
        client = GraphServiceClient(credentials=credential, scopes=[])
        source = EmployeeSourceMsGraph(client, config.graph.employee_group.id)
        async for _employee in source.stream_employees(limit):
            pass
    finally:
        credential.close()


def record_employee_source(limit: int, output: Path) -> None:
    output = _private_output_path(output)
    old_umask = os.umask(0o077)
    try:
        recorder = vcr.VCR(
            record_mode=RecordMode.ONCE,
            ignore_hosts=["login.microsoftonline.com"],
            filter_headers=["authorization", "cookie", "proxy-authorization"],
            filter_query_parameters=["access_token", "api_key"],
            before_record_response=_filter_response_headers,
            decode_compressed_response=True,
        )
        with recorder.use_cassette(  # pyright: ignore[reportUnknownMemberType]
            str(output), record_on_exception=False
        ):
            asyncio.run(_capture(limit))
        _ = output.chmod(0o600)
    finally:
        _ = os.umask(old_umask)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--limit", type=_positive_limit, required=True)
    _ = parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    limit = cast(int, arguments.limit)
    output = cast(Path, arguments.output)
    try:
        record_employee_source(limit, output)
    except Exception:  # noqa: BLE001 - provider errors may include identity details
        parser.exit(1, "Graph recording failed; no cassette was published.\n")
    print("Graph cassette recording completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
