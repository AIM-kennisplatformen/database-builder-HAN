import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast, final, override
from uuid import UUID

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.responses import JSONResponse

from api.routes.operations import (
    OperationRunResponse,
    get_operation_run,
)
from api.routes.ubwfris.snapshots.ingest import (
    UbwfrisIngestResponse,
    upload_ib_workbook,
    upload_rha_workbook,
)
from domain.models.base import PersistedRecord
from domain.models.ubwfris import (
    IbRow,
    RhaRow,
    UbwfrisFailureSummary,
    UbwfrisRow,
    UbwfrisSuccessSummary,
    UbwfrisWorkbook,
)
from domain.ports.operation_run_store import OperationRun
from domain.ports.ubwfris.ubwfris_parser import ParsedUbwfrisRow
from infrastructure.postgres.json_serialization import record_to_json


def _ib_row(row_number: int = 1, *, valid: bool = True) -> IbRow:
    return IbRow(
        row_number=row_number,
        project_id="project" if valid else "",
        project_name="Project",
        employee_name="Employee",
        budgeted_hours=Decimal(10),
        projected_hours=Decimal(8),
        booked_hours=Decimal(4),
        period=202601,
        remaining_hours=Decimal(6),
        cost_center="center",
    )


def _rha_row() -> RhaRow:
    from datetime import date

    return RhaRow(
        row_number=1,
        employee_number="1",
        employee_name="Employee",
        project_manager="Manager",
        project_id="project",
        project_status="active",
        project_name="Project",
        subproject_id="subproject",
        subproject_status="active",
        subproject_name="Subproject",
        cost_center="center",
        project_type="type",
        main_department="department",
        academy="academy",
        main_department_name="Department",
        employment_cost_center="center",
        registration_date=date(2026, 1, 1),
        hours=Decimal(8),
        parttime_percentage=100,
    )


class FakeParser[T: UbwfrisRow]:
    def __init__(self, rows: Sequence[T], *, broken: bool = False) -> None:
        self.rows: list[T] = list(rows)
        self.broken: bool = broken

    def parse_ubwfris_rows(
        self, workbook: UbwfrisWorkbook[T]
    ) -> list[ParsedUbwfrisRow[T]]:
        assert workbook.file == b"same-workbook"
        if self.broken:
            raise RuntimeError("private parser exception")
        return [
            ParsedUbwfrisRow(row, row_number=index, total_rows=len(self.rows))
            for index, row in enumerate(self.rows, start=1)
        ]


class ParsedRowsParser[T: UbwfrisRow]:
    def __init__(self, rows: Sequence[ParsedUbwfrisRow[T]]) -> None:
        self.rows: Sequence[ParsedUbwfrisRow[T]] = rows

    def parse_ubwfris_rows(
        self, workbook: UbwfrisWorkbook[T]
    ) -> Sequence[ParsedUbwfrisRow[T]]:
        assert workbook.file == b"same-workbook"
        return self.rows


class FakeWriter[T: UbwfrisRow]:
    kind: str

    def __init__(self, kind: str = "ubwfris.ib") -> None:
        self.kind = kind
        self.operations: dict[UUID, OperationRun] = {}
        self.owners: dict[UUID, str] = {}
        self.staged: dict[str, list[T]] = {}
        self.staging_calls: list[tuple[str, list[T]]] = []
        self.published: set[str] = set()
        self.published_rows: list[T] = []

    async def begin_operation(
        self, operation_id: UUID, principal_id: str, snapshot_id: str
    ) -> None:
        self.operations[operation_id] = OperationRun(
            id=operation_id,
            kind=self.kind,
            status="running",
            started_at=datetime.now(UTC),
            finished_at=None,
            summary={},
            failure_code=None,
            domain_ids={
                "snapshot_id": snapshot_id,
                "row_type": self.kind.removeprefix("ubwfris."),
            },
        )
        self.owners[operation_id] = principal_id

    async def begin_snapshot(self, snapshot_id: str) -> None:
        if snapshot_id in self.published:
            from domain.exceptions.ubwfris_ingest_errors import DuplicateUpload

            raise DuplicateUpload("duplicate")
        self.staged[snapshot_id] = []

    async def stage_ubwfris_rows(self, snapshot_id: str, rows: Sequence[T]) -> int:
        self.staging_calls.append((snapshot_id, list(rows)))
        self.staged[snapshot_id].extend(rows)
        return len(rows)

    async def publish_snapshot(
        self, snapshot_id: str, operation_id: UUID, summary: UbwfrisSuccessSummary
    ) -> None:
        self.published_rows.extend(self.staged.pop(snapshot_id))
        self.published.add(snapshot_id)
        self._finish(operation_id, "complete", summary, None)

    async def discard_snapshot(self, snapshot_id: str) -> None:
        self.staged.pop(snapshot_id, None)

    async def fail_operation(
        self,
        operation_id: UUID,
        failure_code: str,
        summary: UbwfrisFailureSummary,
        *,
        interrupted: bool = False,
    ) -> None:
        self._finish(
            operation_id,
            "interrupted" if interrupted else "failed",
            summary,
            failure_code,
        )

    def _finish(
        self,
        operation_id: UUID,
        status: str,
        summary: PersistedRecord,
        failure_code: str | None,
    ) -> None:
        run = self.operations[operation_id]
        self.operations[operation_id] = OperationRun(
            id=run.id,
            kind=run.kind,
            status=status,
            started_at=run.started_at,
            finished_at=datetime.now(UTC),
            summary=record_to_json(summary),
            failure_code=failure_code,
            domain_ids=run.domain_ids,
        )

    async def get_operation_run(
        self, operation_id: UUID, principal_id: str
    ) -> OperationRun | None:
        run = self.operations.get(operation_id)
        if run is None or self.owners[operation_id] != principal_id:
            return None
        return run


class FailingWriter(FakeWriter[IbRow]):
    def __init__(self, failure_phase: str) -> None:
        super().__init__()
        self.failure_phase: str = failure_phase
        self.discarded_snapshots: list[str] = []

    @override
    async def begin_snapshot(self, snapshot_id: str) -> None:
        if self.failure_phase == "begin":
            raise RuntimeError("private database connection detail")
        await super().begin_snapshot(snapshot_id)

    @override
    async def stage_ubwfris_rows(self, snapshot_id: str, rows: Sequence[IbRow]) -> int:
        if self.failure_phase == "stage":
            self.staged[snapshot_id] = list(rows)
            raise RuntimeError("private database connection detail")
        return await super().stage_ubwfris_rows(snapshot_id, rows)

    @override
    async def publish_snapshot(
        self, snapshot_id: str, operation_id: UUID, summary: UbwfrisSuccessSummary
    ) -> None:
        if self.failure_phase == "publish":
            raise RuntimeError("private database connection detail")
        await super().publish_snapshot(snapshot_id, operation_id, summary)

    @override
    async def discard_snapshot(self, snapshot_id: str) -> None:
        self.discarded_snapshots.append(snapshot_id)
        await super().discard_snapshot(snapshot_id)


class MemoryUpload:
    async def read(self) -> bytes:
        return b"same-workbook"


def _file() -> UploadFile:
    return cast(UploadFile, cast(object, MemoryUpload()))


type UploadResponse = UbwfrisIngestResponse | JSONResponse


def _json_body(response: UploadResponse) -> dict[str, Any]:
    if isinstance(response, JSONResponse):
        return json.loads(bytes(response.body))
    return response.model_dump(mode="json")


def _assert_operation_owner_scoped(
    operation_id: UUID, writer: FakeWriter[UbwfrisRow]
) -> OperationRunResponse:
    async def read_status() -> tuple[OperationRunResponse, HTTPException]:
        owned = await get_operation_run(operation_id, "owner", writer)
        with pytest.raises(HTTPException) as hidden_error:
            await get_operation_run(operation_id, "other", writer)
        return owned, hidden_error.value

    owned, hidden = asyncio.run(read_status())
    assert hidden.status_code == 404
    return owned


def _stored_summary(operation: OperationRun) -> dict[str, object]:
    return operation.summary


def test_ib_upload_returns_json_result_and_owner_scoped_operation() -> None:
    writer = FakeWriter[IbRow]("ubwfris.ib")

    async def upload():
        return await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )

    response = asyncio.run(upload())
    assert isinstance(response, UbwfrisIngestResponse)
    assert response.row_type == "ib"
    assert response.created_rows == 1
    assert len(writer.published_rows) == 1
    owned = _assert_operation_owner_scoped(
        response.operation_id, cast(FakeWriter[UbwfrisRow], writer)
    )
    assert owned.status == "complete"
    assert owned.kind == "ubwfris.ib"
    assert owned.id == response.operation_id
    assert isinstance(owned.summary, dict)
    assert isinstance(owned.domain_ids, dict)
    assert owned.model_dump(mode="json")["summary"] == {
        "total_rows": 1,
        "processed_rows": 1,
        "created_rows": 1,
        "skipped_rows": 0,
        "skipped_row_numbers": [],
    }
    assert owned.model_dump(mode="json")["domain_ids"] == {
        "snapshot_id": response.snapshot_id,
        "row_type": "ib",
    }


def test_rha_upload_returns_json_result_and_owner_scoped_operation() -> None:
    writer = FakeWriter[RhaRow]("ubwfris.rha")

    async def upload():
        return await upload_rha_workbook(
            _file(), "owner", FakeParser([_rha_row()]), writer
        )

    response = asyncio.run(upload())
    assert isinstance(response, UbwfrisIngestResponse)
    assert response.row_type == "rha"
    assert response.created_rows == 1
    assert len(writer.published_rows) == 1
    owned = _assert_operation_owner_scoped(
        response.operation_id, cast(FakeWriter[UbwfrisRow], writer)
    )
    assert owned.status == "complete"
    assert owned.kind == "ubwfris.rha"
    assert owned.id == response.operation_id
    assert isinstance(owned.summary, dict)
    assert isinstance(owned.domain_ids, dict)
    assert owned.model_dump(mode="json")["summary"] == {
        "total_rows": 1,
        "processed_rows": 1,
        "created_rows": 1,
        "skipped_rows": 0,
        "skipped_row_numbers": [],
    }
    assert owned.model_dump(mode="json")["domain_ids"] == {
        "snapshot_id": response.snapshot_id,
        "row_type": "rha",
    }


def test_duplicate_upload_returns_distinct_failed_operation_and_keeps_published_rows() -> (
    None
):
    writer = FakeWriter[IbRow]()

    async def exercise():
        first = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )
        duplicate = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )
        duplicate_body = _json_body(duplicate)
        status = await get_operation_run(
            UUID(cast(str, duplicate_body["operation_id"])), "owner", writer
        )
        return first, duplicate, status

    first, duplicate, status = asyncio.run(exercise())
    duplicate_body = _json_body(duplicate)
    assert isinstance(first, UbwfrisIngestResponse)
    assert isinstance(duplicate, JSONResponse)
    assert first.operation_id != UUID(cast(str, duplicate_body["operation_id"]))
    assert duplicate.status_code == 409
    assert duplicate_body["error"]["code"] == "ubwfris.duplicate_upload"
    assert status.status == "failed"
    assert status.failure_code == "ubwfris.duplicate_upload"
    assert len(writer.published_rows) == 1


def test_mixed_valid_and_unusable_rows_publish_valid_rows_and_report_skips() -> None:
    writer = FakeWriter[IbRow]()

    async def exercise():
        imported = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row(1), _ib_row(2, valid=False)]), writer
        )
        assert isinstance(imported, UbwfrisIngestResponse)
        duplicate = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )
        status = await get_operation_run(imported.operation_id, "owner", writer)
        return imported, duplicate, status

    imported, duplicate, status = asyncio.run(exercise())
    assert isinstance(imported, UbwfrisIngestResponse)
    assert isinstance(duplicate, JSONResponse)
    assert duplicate.status_code == 409
    assert imported.created_rows == 1
    assert imported.skipped_rows == 1
    assert imported.skipped_row_numbers == [2]
    assert len(writer.published_rows) == 1
    assert status.status == "complete"
    status_summary = status.model_dump(mode="json")["summary"]
    assert status_summary["skipped_rows"] == 1
    assert status_summary["skipped_row_numbers"] == [2]
    assert len(writer.staging_calls) == 1


def test_unparseable_rows_are_skipped_and_valid_rows_are_published() -> None:
    writer = FakeWriter[IbRow]()
    parser = ParsedRowsParser(
        [
            ParsedUbwfrisRow(_ib_row(), row_number=1, total_rows=2),
            ParsedUbwfrisRow(None, row_number=2, total_rows=2),
        ]
    )

    async def upload():
        return await upload_ib_workbook(_file(), "owner", parser, writer)

    response = asyncio.run(upload())
    assert isinstance(response, UbwfrisIngestResponse)
    assert response.created_rows == 1
    assert response.skipped_rows == 1
    assert response.skipped_row_numbers == [2]
    assert len(writer.published_rows) == 1


def test_duplicate_parsed_row_number_is_skipped_and_valid_row_is_published() -> None:
    writer = FakeWriter[IbRow]()
    parser = ParsedRowsParser(
        [
            ParsedUbwfrisRow(_ib_row(), row_number=1, total_rows=2),
            ParsedUbwfrisRow(_ib_row(2), row_number=1, total_rows=2),
        ]
    )

    async def upload():
        return await upload_ib_workbook(_file(), "owner", parser, writer)

    response = asyncio.run(upload())
    assert isinstance(response, UbwfrisIngestResponse)
    assert response.created_rows == 1
    assert response.skipped_rows == 1
    assert response.skipped_row_numbers == [1]
    assert len(writer.published_rows) == 1


def test_all_unusable_rows_still_fail_without_publishing() -> None:
    writer = FakeWriter[IbRow]()

    async def upload():
        return await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row(1, valid=False)]), writer
        )

    response = asyncio.run(upload())
    assert isinstance(response, JSONResponse)
    assert response.status_code == 422
    body = _json_body(response)
    assert body["summary"]["skipped_rows"] == 1
    assert body["summary"]["skipped_row_numbers"] == [1]
    assert writer.published_rows == []
    assert writer.staging_calls == []


def test_parser_failure_is_safe_and_same_bytes_can_be_retried() -> None:
    writer = FakeWriter[IbRow]()

    async def exercise():
        failed = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()], broken=True), writer
        )
        retried = await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )
        return failed, retried

    failed, retried = asyncio.run(exercise())
    assert isinstance(failed, JSONResponse)
    assert isinstance(retried, UbwfrisIngestResponse)
    assert failed.status_code == 500
    assert "private parser exception" not in str(_json_body(failed))
    assert retried.created_rows == 1
    assert len(writer.published_rows) == 1


@pytest.mark.parametrize("failure_phase", ["begin", "stage", "publish"])
def test_writer_failure_is_safe_and_discards_unpublished_snapshot(
    failure_phase: str,
) -> None:
    writer = FailingWriter(failure_phase)

    async def upload():
        return await upload_ib_workbook(
            _file(), "owner", FakeParser([_ib_row()]), writer
        )

    response = asyncio.run(upload())

    assert isinstance(response, JSONResponse)
    assert response.status_code == 503
    body = _json_body(response)
    assert body["error"]["code"] == "ubwfris.store_unavailable"
    assert "private database connection detail" not in str(body)
    operation_id = UUID(cast(str, body["operation_id"]))
    operation = writer.operations[operation_id]
    assert operation.status == "failed"
    assert operation.failure_code == "ubwfris.store_unavailable"
    assert _stored_summary(operation)["published_rows"] == 0
    assert writer.staged == {}
    assert writer.published_rows == []
    if failure_phase == "begin":
        assert writer.discarded_snapshots == []
    else:
        assert writer.discarded_snapshots == [body["snapshot_id"]]


def test_cancelled_ingest_persists_interrupted_operation() -> None:
    import anyio

    operation_id = UUID("00000000-0000-0000-0000-000000000123")

    @final
    class BlockingWriter(FakeWriter[IbRow]):
        def __init__(self) -> None:
            super().__init__()
            self.staging_started = anyio.Event()

        @override
        async def stage_ubwfris_rows(
            self, snapshot_id: str, rows: Sequence[IbRow]
        ) -> int:
            self.staged[snapshot_id] = list(rows)
            self.staging_started.set()
            await anyio.sleep_forever()
            return len(rows)

    from domain.models.ubwfris import UbwfrisIngestRequest
    from domain.use_cases.ubwfris_ingest import ingest_ubwfris_workbook

    writer = BlockingWriter()

    async def exercise() -> None:
        with anyio.CancelScope() as scope:
            async with anyio.create_task_group() as task_group:

                async def ingest() -> None:
                    await ingest_ubwfris_workbook(
                        UbwfrisIngestRequest(UbwfrisWorkbook[IbRow](b"same-workbook")),
                        FakeParser([_ib_row()]),
                        writer,
                        "snapshot",
                        operation_id,
                        "owner",
                    )

                task_group.start_soon(ingest)
                await writer.staging_started.wait()
                scope.cancel()

    asyncio.run(exercise())
    run = writer.operations[operation_id]
    assert run.status == "interrupted"
    assert run.failure_code == "request_interrupted"
    assert _stored_summary(run)["processed_rows"] == 1
    assert writer.staged == {}
