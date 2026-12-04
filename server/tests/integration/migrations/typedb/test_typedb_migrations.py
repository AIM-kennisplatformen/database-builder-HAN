from pathlib import Path

import pytest
from integration.fixtures.typedb_migrations import migration_database, migrations_dir
from typedb.common.exception import TypeDBDriverException
from typedb.driver import (
    TransactionType,
)

from infrastructure.shared.typedb.client import TypeDbClient
from migrations.typedb.migrate import migrate

__all__ = ["migration_database", "migrations_dir"]


def revisions(typedb_client: TypeDbClient) -> set[str]:
    with typedb_client.sync_transaction(TransactionType.READ) as transaction:
        answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "match $migration isa typedb_migration, has typedb_migration_revision $revision; "
            + 'fetch { "revision": $revision };'
        ).resolve()
        documents = list(answer.as_concept_documents())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType, reportUnknownVariableType]
    return {document["revision"] for document in documents}  # pyright: ignore[reportUnknownVariableType]


def test_up_orders_migrations_and_applies_only_pending_files(
    migration_database: TypeDbClient, migrations_dir: Path
) -> None:
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == [
        "001",
        "002",
    ]
    assert revisions(migration_database) == {"001", "002"}
    # Reapplying this changed text would fail, so success demonstrates tracking.
    _ = (migrations_dir / "001.tql").write_text(
        "Invalid already applied migration.", encoding="utf-8"
    )
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == []
    _ = (migrations_dir / "003.tql").write_text(
        "define attribute probe_enabled, value boolean; probe_entity owns probe_enabled;",
        encoding="utf-8",
    )
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == ["003"]
    assert revisions(migration_database) == {"001", "002", "003"}
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "given $label: string, $score: integer, $enabled: boolean; insert "
            + "$entity isa probe_entity, has probe_label == $label, "
            + "has probe_score == $score, has probe_enabled == $enabled;",
            given_rows=[{"label": "Noor", "score": 7, "enabled": True}],
        ).resolve()
        transaction.commit()


def test_down_reverts_one_revision_and_up_can_reapply_it(
    migration_database: TypeDbClient, migrations_dir: Path
) -> None:
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == [
        "001",
        "002",
    ]
    assert migrate(migration_database, "down", migrations_dir=migrations_dir) == ["002"]
    assert revisions(migration_database) == {"001"}
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == ["002"]
    assert revisions(migration_database) == {"001", "002"}
    assert migrate(migration_database, "down", migrations_dir=migrations_dir) == ["002"]
    assert migrate(migration_database, "down", migrations_dir=migrations_dir) == ["001"]
    assert revisions(migration_database) == set()
    assert migrate(migration_database, "down", migrations_dir=migrations_dir) == []


def test_failed_up_rolls_back_schema_and_pending_revisions(
    migration_database: TypeDbClient, migrations_dir: Path
) -> None:
    (migrations_dir / "002.tql").rename(migrations_dir / "002.pending")
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == ["001"]
    (migrations_dir / "002.pending").rename(migrations_dir / "002.tql")
    _ = (migrations_dir / "003.tql").write_text("Invalid TypeQL.", encoding="utf-8")
    with pytest.raises(TypeDBDriverException):
        migrate(migration_database, "up", migrations_dir=migrations_dir)
    assert revisions(migration_database) == {"001"}
    # A leaked integer definition from 002 would make this conflicting definition fail.
    with migration_database.sync_transaction(TransactionType.SCHEMA) as transaction:
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "define attribute probe_score, value string;"
        ).resolve()
        transaction.commit()


def test_down_with_stored_data_preserves_data_and_revision(
    migration_database: TypeDbClient, migrations_dir: Path
) -> None:
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == [
        "001",
        "002",
    ]
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "given $label: string, $score: integer; insert "
            + "$entity isa probe_entity, has probe_label == $label, has probe_score == $score;",
            given_rows=[{"label": "Noor", "score": 7}],
        ).resolve()
        transaction.commit()
    with pytest.raises(TypeDBDriverException):
        migrate(migration_database, "down", migrations_dir=migrations_dir)
    assert revisions(migration_database) == {"001", "002"}
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            "given $label: string; match $entity isa probe_entity, "
            + 'has probe_label == $label, has probe_score $score; fetch { "score": $score };',
            given_rows=[{"label": "Noor"}],
        ).resolve()
        documents = list(answer.as_concept_documents())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType, reportUnknownVariableType]
    assert documents == [{"score": 7}]


def test_bundled_migrations_round_trip(migration_database: TypeDbClient) -> None:
    directory = (
        Path(__file__).resolve().parents[4] / "migrations" / "typedb" / "versions"
    )
    expected = sorted(
        path.stem
        for path in directory.glob("*.tql")
        if not path.name.endswith(".down.tql")
    )
    assert migrate(migration_database, "up") == expected
    assert revisions(migration_database) == set(expected)
    for revision in reversed(expected):
        assert migrate(migration_database, "down") == [revision]
    assert revisions(migration_database) == set()
    assert migrate(migration_database, "down") == []
    assert migrate(migration_database, "up") == expected
