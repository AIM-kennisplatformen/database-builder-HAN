from pathlib import Path
from shutil import copy2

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
        answer = transaction.query(
            "match $migration isa typedb_migration, has typedb_migration_revision $revision; "
            + 'fetch { "revision": $revision };'
        ).resolve()
        documents = list(answer.as_concept_documents())
    return {document["revision"] for document in documents}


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
        _ = transaction.query(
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
        _ = transaction.query("define attribute probe_score, value string;").resolve()
        transaction.commit()


def test_down_with_stored_data_preserves_data_and_revision(
    migration_database: TypeDbClient, migrations_dir: Path
) -> None:
    assert migrate(migration_database, "up", migrations_dir=migrations_dir) == [
        "001",
        "002",
    ]
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(
            "given $label: string, $score: integer; insert "
            + "$entity isa probe_entity, has probe_label == $label, has probe_score == $score;",
            given_rows=[{"label": "Noor", "score": 7}],
        ).resolve()
        transaction.commit()
    with pytest.raises(TypeDBDriverException):
        migrate(migration_database, "down", migrations_dir=migrations_dir)
    assert revisions(migration_database) == {"001", "002"}
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        answer = transaction.query(
            "given $label: string; match $entity isa probe_entity, "
            + 'has probe_label == $label, has probe_score $score; fetch { "score": $score };',
            given_rows=[{"label": "Noor"}],
        ).resolve()
        documents = list(answer.as_concept_documents())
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


def test_document_can_exist_without_title_before_ingestion(
    migration_database: TypeDbClient,
) -> None:
    _ = migrate(migration_database, "up")
    key: dict[str, object] = {"identity": '["drive-1","item-1"]'}
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(
            """given $identity: string;
            insert $document isa document, has identity == $identity,
              has drive_id "drive-1", has item_id "item-1",
              has file_name "Source file.pdf";""",
            given_rows=[key],
        ).resolve()
        transaction.commit()
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        result = transaction.query(
            """given $identity: string;
            match $document isa document, has identity == $identity,
              has file_name $file_name;
            not { $document has title $title; };
            fetch { "file_name": $file_name };""",
            given_rows=[key],
        ).resolve()
        assert list(result.as_concept_documents()) == [{"file_name": "Source file.pdf"}]


def test_annotation_schema_extends_existing_graph_facts(
    migration_database: TypeDbClient, tmp_path: Path
) -> None:
    directory = (
        Path(__file__).resolve().parents[4] / "migrations" / "typedb" / "versions"
    )
    for revision in range(1, 6):
        _ = copy2(directory / f"{revision:03}.tql", tmp_path)
    _ = migrate(migration_database, "up", migrations_dir=tmp_path)
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(
            """insert
            $person isa person, has person_id "employee-1";
            $topic isa topic, has graph_fact_id "topic-1", has name "Research";
            $project isa project, has project_id_ubwfris "P-1", has name "Imported";
            (person: $person, topic: $topic) isa competency, has graph_fact_id "skill-1";
            (person: $person, project: $project) isa project_management,
              has graph_fact_id "management-1";"""
        ).resolve()
        transaction.commit()
    _ = migrate(migration_database, "up")
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(
            r"""match
            $imported isa project, has project_id_ubwfris "P-1";
            $topic isa topic, has name "Research";
            insert
            $manual isa project, has project_id_manual "M-1", has name "Manual";
            $card isa contact_card, has graph_fact_id "card-1", has mail "research@example.test";
            $document isa document, has identity "[\"drive-1\",\"item-1\"]",
              has drive_id "drive-1", has item_id "item-1", has file_name "notes.pdf", has title "Notes";
            (owner: $manual, contact: $card) isa contact_association, has graph_fact_id "contact-1";
            (subject: $manual, topic: $topic) isa competency, has graph_fact_id "topic-project";
            (subject: $document, topic: $topic) isa competency, has graph_fact_id "topic-document";
            (subject: $manual, project: $imported) isa project_association,
              has graph_fact_id "project-association";
            (subject: $document, project: $manual) isa project_association,
              has graph_fact_id "document-project";
            (subject: $document) isa metadata_association,
              has metadata_key "language", has metadata_value "Dutch";"""
        ).resolve()
        transaction.commit()
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        result = transaction.query(
            """match
            $person isa person, has person_id $person_id;
            $topic isa topic, has name $topic_name;
            $imported isa project, has project_id_ubwfris $imported_id;
            (subject: $person, topic: $topic) isa competency;
            (subject: $person, project: $imported) isa project_management;
            $manual isa project, has project_id_manual $manual_id;
            (subject: $manual, project: $imported) isa project_association;
            (owner: $manual, contact: $card) isa contact_association;
            $card has mail $mail;
            (subject: $manual, topic: $topic) isa topic_association;
            (subject: $document, topic: $topic) isa topic_association;
            (subject: $document, project: $manual) isa project_association;
            (subject: $document) isa metadata_association,
              has metadata_key "language", has metadata_value $language;
            fetch {
              "person": $person_id, "topic": $topic_name, "imported_project": $imported_id,
              "manual_project": $manual_id, "mail": $mail,
              "language": $language
            };"""
        ).resolve()
        assert list(result.as_concept_documents()) == [
            {
                "person": "employee-1",
                "topic": "Research",
                "imported_project": "P-1",
                "manual_project": "M-1",
                "mail": "research@example.test",
                "language": "Dutch",
            }
        ]
