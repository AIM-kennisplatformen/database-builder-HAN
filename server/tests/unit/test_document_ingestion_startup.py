from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, final
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI

import main


def _mock_runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[FastAPI, dict[str, Any]]:
    calls: list[str] = []
    cleanup_order: list[str] = []
    resources: dict[str, Any] = {}
    resource_objects: dict[str, Any] = {}
    adapters: list[Any] = []

    class Resource:
        name: str

        def __init__(self, name: str) -> None:
            self.name = name
            resources[name] = Mock()
            resource_objects[name] = self

        async def aclose(self) -> None:
            cleanup_order.append(self.name)
            resources[self.name].aclose()

        def close(self) -> None:
            cleanup_order.append(self.name)
            resources[self.name].close()

    @final
    class VectorBase(Resource):
        def __init__(self) -> None:
            super().__init__("qdrant_base")
            calls.append("qdrant_base.construct")

    @final
    class TypeDbBaseFake(Resource):
        def __init__(self) -> None:
            super().__init__("typedb_base")
            calls.append("typedb_base.construct")

    @final
    class VectorStore:
        base: VectorBase

        def __init__(self, base: VectorBase) -> None:
            self.base = base
            adapters.append(self)

    @final
    class IngestedStore:
        base: TypeDbBaseFake

        def __init__(self, base: TypeDbBaseFake) -> None:
            self.base = base
            adapters.append(self)

    @final
    class Pool:
        async def __aenter__(self) -> object:
            return self

        async def __aexit__(self, *_args: object) -> None:
            cleanup_order.append("pool")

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

    def make_qdrant_base() -> VectorBase:
        return VectorBase()

    def make_typedb_base() -> TypeDbBaseFake:
        return TypeDbBaseFake()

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
    monkeypatch.setattr(main, "QdrantBase", make_qdrant_base)
    monkeypatch.setattr(main, "QdrantDocumentVectorStore", VectorStore)
    monkeypatch.setattr(main, "TypeDbBase", make_typedb_base)
    monkeypatch.setattr(main, "TypeDbIngestedDocumentStore", IngestedStore)
    monkeypatch.setattr(main, "GroupDriveSourceMsGraph", make_mock)
    monkeypatch.setattr(main, "AsyncConnectionPool", ConnectionPool)
    monkeypatch.setattr(main, "DocumentStorePostgres", postgres_store)
    monkeypatch.setattr(main, "EmployeeWriterPostgres", make_employee_writer)
    monkeypatch.setattr(main, "interrupt_ubwfris_snapshots", AsyncMock())

    return FastAPI(), {
        "calls": Mock(side_effect=lambda: calls),
        "cleanup_order": cleanup_order,
        "resources": resources,
        "resource_objects": resource_objects,
        "adapters": adapters,
    }


@pytest.mark.anyio
async def test_lifespan_constructs_document_stores_before_serving_and_closes_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, recorded = _mock_runtime(monkeypatch)
    async with main.lifespan(app):
        assert recorded["calls"]() == [
            "qdrant_base.construct",
            "typedb_base.construct",
        ]

    resources = recorded["resources"]
    resource_objects = recorded["resource_objects"]
    adapters = recorded["adapters"]
    assert len(adapters) == 2
    assert adapters[0].base is resource_objects["qdrant_base"]
    assert adapters[1].base is resource_objects["typedb_base"]
    resources["qdrant_base"].aclose.assert_called_once_with()
    resources["typedb_base"].close.assert_called_once_with()
    resources["content"].aclose.assert_called_once_with()
    resources["vectorizer"].aclose.assert_called_once_with()
    assert recorded["cleanup_order"] == [
        "pool",
        "typedb_base",
        "qdrant_base",
        "vectorizer",
        "content",
    ]


@pytest.mark.anyio
async def test_lifespan_closes_constructed_resources_when_startup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, recorded = _mock_runtime(monkeypatch)

    async def fail_after_resources_are_constructed(_pool: object) -> None:
        raise RuntimeError("startup operation unavailable")

    monkeypatch.setattr(
        main, "interrupt_ubwfris_snapshots", fail_after_resources_are_constructed
    )

    lifespan_context = main.lifespan(app)
    with pytest.raises(RuntimeError, match="startup operation unavailable"):
        await lifespan_context.__aenter__()

    resources = recorded["resources"]
    resources["qdrant_base"].aclose.assert_called_once_with()
    resources["typedb_base"].close.assert_called_once_with()
    resources["content"].aclose.assert_called_once_with()
    resources["vectorizer"].aclose.assert_called_once_with()
    assert recorded["cleanup_order"] == [
        "pool",
        "typedb_base",
        "qdrant_base",
        "vectorizer",
        "content",
    ]


@pytest.mark.anyio
async def test_lifespan_runs_remaining_cleanups_when_one_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, recorded = _mock_runtime(monkeypatch)
    resources = recorded["resources"]

    async def run_lifespan() -> None:
        async with main.lifespan(app):
            resources["qdrant_base"].aclose.side_effect = RuntimeError(
                "Qdrant close failed"
            )

    with pytest.raises(RuntimeError, match="Qdrant close failed"):
        await run_lifespan()

    resources["qdrant_base"].aclose.assert_called_once_with()
    resources["typedb_base"].close.assert_called_once_with()
    resources["content"].aclose.assert_called_once_with()
    resources["vectorizer"].aclose.assert_called_once_with()
    assert recorded["cleanup_order"] == [
        "pool",
        "typedb_base",
        "qdrant_base",
        "vectorizer",
        "content",
    ]
