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
            insert $document isa document, has document_id == $identity,
              has drive_id "drive-1", has item_id "item-1",
              has file_name "Source file.pdf";""",
            given_rows=[key],
        ).resolve()
        transaction.commit()
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        result = transaction.query(
            """given $identity: string;
            match $document isa document, has document_id == $identity,
              has file_name $file_name;
            not { $document has title $title; };
            fetch { "file_name": $file_name };""",
            given_rows=[key],
        ).resolve()
        assert list(result.as_concept_documents()) == [{"file_name": "Source file.pdf"}]


@pytest.mark.parametrize(
    "query",
    [
        """insert $person isa person, has person_id "P";
        (ubwfris_subject: $person) isa account_link_ubwfris, has external_id_ubwfris "E1";
        (ubwfris_subject: $person) isa account_link_ubwfris, has external_id_ubwfris "E2";""",
        """insert $topic isa topic, has topic_name "Research";
        (topic: $topic) isa competency;""",
        """insert $person isa person, has person_id "P";
        $project isa project, has project_id_manual "M";
        (document: $person, project: $project) isa project_material;""",
        """insert $person isa person, has person_id "P";
        $project isa project, has project_id_manual "M";
        $cost isa cost_center, has cost_center_id_ubwfris "C";
        (person: $person, project: $project, cost_center: $cost) isa hours_declaration_ib;""",
    ],
    ids=[
        "second-ubwfris-account",
        "missing-topic-subject",
        "wrong-contributor-type",
        "missing-ib-measures",
    ],
)
def test_active_schema_rejects_invalid_domain_facts(
    migration_database: TypeDbClient, query: str
) -> None:
    _ = migrate(migration_database, "up")

    def insert_fact() -> None:
        with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
            _ = transaction.query(query).resolve()
            transaction.commit()

    with pytest.raises(TypeDBDriverException):
        insert_fact()


def test_active_schema_supports_typed_contributions_and_annotations(
    migration_database: TypeDbClient,
) -> None:
    _ = migrate(migration_database, "up")
    with migration_database.sync_transaction(TransactionType.WRITE) as transaction:
        _ = transaction.query(
            """insert
            $person isa person, has person_id "person-1";
            $imported isa project, has project_id_ubwfris "P-1";
            $manual isa project, has project_id_manual "M-1";
            $document isa document, has document_id "document-1", has drive_id "drive-1",
              has item_id "item-1", has file_name "research.pdf";
            $authorship isa authoring, links (person: $person, document: $document);
            (document: $document, project: $imported) isa project_material;
            (person: $person, project: $manual) isa project_participation;
            $management isa project_management, links (person: $person, project: $imported),
              has provenance_id "management-1";
            (subject: $authorship) isa annotated_metadata,
              has metadata_key "source", has metadata_value "editor";
            (subject: $management) isa annotated_metadata,
              has metadata_key "source", has metadata_value "workbook";"""
        ).resolve()
        transaction.commit()
    with migration_database.sync_transaction(TransactionType.READ) as transaction:
        result = transaction.query(
            """match
            $authorship isa document_contribution,
              links (person: $person, document: $document);
            $person has person_id $person_id;
            $document has document_id $document_id;
            (document: $document, project: $imported) isa project_material;
            $imported has project_id_ubwfris $imported_id;
            (person: $person, project: $manual) isa project_participation;
            $manual has project_id_manual $manual_id;
            $management isa project_participation, links (person: $person, project: $imported),
              has provenance_id "management-1";
            (subject: $authorship) isa annotated_metadata,
              has metadata_key "source", has metadata_value $source;
            (subject: $management) isa annotated_metadata,
              has metadata_key "source", has metadata_value $management_source;
            fetch { "person": $person_id, "document": $document_id,
              "imported_project": $imported_id, "manual_project": $manual_id,
              "source": $source, "management_source": $management_source };"""
        ).resolve()
        assert list(result.as_concept_documents()) == [
            {
                "person": "person-1",
                "document": "document-1",
                "imported_project": "P-1",
                "manual_project": "M-1",
                "source": "editor",
                "management_source": "workbook",
            }
        ]
