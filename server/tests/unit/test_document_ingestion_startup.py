from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, final
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI

import main


def _mock_runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[FastAPI, dict[str, Any]]:
    calls: list[str] = []
    resources: dict[str, Any] = {}

    class Resource:
        name: str

        def __init__(self, name: str) -> None:
            self.name = name
            resources[name] = Mock()

        async def aclose(self) -> None:
            resources[self.name].aclose()

    @final
    class VectorStore(Resource):
        def __init__(self) -> None:
            super().__init__("qdrant")
            calls.append("qdrant.construct")

    @final
    class IngestedStore(Resource):
        def __init__(self) -> None:
            super().__init__("typedb")
            calls.append("typedb.construct")

        def close(self) -> None:
            resources[self.name].close()

    @final
    class Pool:
        async def __aenter__(self) -> object:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    @final
    class ConnectionPool:
        pool: Pool

        def __init__(self, **_kwargs: object) -> None:
            self.pool = Pool()

        async def __aenter__(self) -> object:
            return await self.pool.__aenter__()

        async def __aexit__(self, *args: object) -> None:
            await self.pool.__aexit__(*args)

        def __getattr__(self, name: str) -> object:
            return getattr(self.pool, name)

    @asynccontextmanager
    async def graph_client() -> AsyncGenerator[object]:
        yield Mock()

    def postgres_store(_pool: object) -> Mock:
        store = Mock()
        store.interrupt_metadata_runs = AsyncMock()
        store.interrupt_document_ingestions = AsyncMock()
        return store

    employee_writer = Mock()
    employee_writer.interrupt_employee_sync_runs = AsyncMock()

    def make_mock(*_args: object) -> Mock:
        return Mock()

    def make_content_source(*_args: object) -> Resource:
        return Resource("content")

    def make_vectorizer() -> Resource:
        return Resource("vectorizer")

    def make_processor() -> Mock:
        return Mock()

    def make_employee_writer(*_args: object) -> Mock:
        return employee_writer

    monkeypatch.setattr(main, "graph_client", graph_client)
    monkeypatch.setattr(main, "EmployeeSourceMsGraph", make_mock)
    monkeypatch.setattr(main, "DocumentMetadataSourceSharePoint", make_mock)
    monkeypatch.setattr(main, "DocumentContentSourceMsGraph", make_content_source)
    monkeypatch.setattr(main, "DoclingContentProcessor", make_processor)
    monkeypatch.setattr(main, "NebiusDocumentVectorizer", make_vectorizer)
    monkeypatch.setattr(main, "QdrantDocumentVectorStore", VectorStore)
    monkeypatch.setattr(main, "TypeDbIngestedDocumentStore", IngestedStore)
    monkeypatch.setattr(main, "GroupDriveSourceMsGraph", make_mock)
    monkeypatch.setattr(main, "AsyncConnectionPool", ConnectionPool)
    monkeypatch.setattr(main, "DocumentStorePostgres", postgres_store)
    monkeypatch.setattr(main, "EmployeeWriterPostgres", make_employee_writer)
    monkeypatch.setattr(main, "interrupt_ubwfris_snapshots", AsyncMock())

    return FastAPI(), {
        "calls": Mock(side_effect=lambda: calls),
        "resources": resources,
        "qdrant_type": VectorStore,
    }


@pytest.mark.anyio
async def test_lifespan_constructs_document_stores_before_serving_and_closes_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, recorded = _mock_runtime(monkeypatch)
    async with main.lifespan(app):
        assert recorded["calls"]() == ["qdrant.construct", "typedb.construct"]

    resources = recorded["resources"]
    resources["qdrant"].aclose.assert_called_once_with()
    resources["typedb"].close.assert_called_once_with()
    resources["content"].aclose.assert_called_once_with()
    resources["vectorizer"].aclose.assert_called_once_with()


@pytest.mark.anyio
async def test_lifespan_closes_constructed_resources_when_startup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, recorded = _mock_runtime(monkeypatch)

    class FailingTypeDb:
        def __init__(self) -> None:
            raise RuntimeError("TypeDB unavailable")

    monkeypatch.setattr(main, "TypeDbIngestedDocumentStore", FailingTypeDb)

    lifespan_context = main.lifespan(app)
    with pytest.raises(RuntimeError, match="TypeDB unavailable"):
        await lifespan_context.__aenter__()

    resources = recorded["resources"]
    resources["qdrant"].aclose.assert_called_once_with()
    resources["content"].aclose.assert_called_once_with()
    resources["vectorizer"].aclose.assert_called_once_with()
