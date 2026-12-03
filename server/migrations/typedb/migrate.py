"""Apply or revert numbered TypeDB migrations through an explicit command."""

import argparse
from collections.abc import Iterator
from pathlib import Path
from typing import Literal, cast

from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import Transaction, TransactionType

from infrastructure.shared.typedb.client import TypeDbClient

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "versions"
_LEDGER_SCHEMA = """define
attribute typedb_migration_revision, value string;
entity typedb_migration, owns typedb_migration_revision @key;
"""
_LEDGER_UPDATES = {
    "up": """given $revision: string;
        insert $migration isa typedb_migration,
          has typedb_migration_revision == $revision;""",
    "down": """given $revision: string;
        match $migration isa typedb_migration,
          has typedb_migration_revision == $revision;
        delete $migration;""",
}


def _read_applied_revisions(transaction: Transaction) -> list[str]:
    answer = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        """match $migration isa typedb_migration, has typedb_migration_revision $revision;
        select $revision;"""
    ).resolve()
    rows = cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))  # pyright: ignore[reportUnknownMemberType]
    revisions: list[str] = []
    for row in rows:
        value = row.get("revision")
        if value is not None:
            revisions.append(value.as_attribute().get_string())
    return revisions


def _validate_revisions(migrations: list[Path], applied: list[str]) -> None:
    available = [migration.stem for migration in migrations]
    numeric_revisions = [int(revision) for revision in available]
    if len(set(numeric_revisions)) != len(numeric_revisions):
        raise RuntimeError(
            "TypeDB migration filenames contain duplicate numeric revisions"
        )
    missing = set(applied).difference(available)
    if missing:
        raise RuntimeError(
            "Applied TypeDB migration revisions have no matching file "
            + ", ".join(sorted(missing))
        )
    if set(applied) != set(available[: len(applied)]):
        raise RuntimeError(
            "Applied TypeDB migrations do not form the available revision sequence"
        )


def migrate(
    client: TypeDbClient,
    direction: Literal["up", "down"],
    *,
    migrations_dir: Path = _MIGRATIONS_DIR,
) -> list[str]:
    """Commit pending revisions or revert the newest revision with its ledger entry."""
    if direction not in {"up", "down"}:
        raise ValueError("TypeDB migration direction must be up or down")
    migrations = sorted(
        (
            path
            for path in migrations_dir.iterdir()
            if path.is_file() and path.suffix == ".tql" and path.stem.isdecimal()
        ),
        key=lambda path: int(path.stem),
    )
    with client.sync_transaction(TransactionType.SCHEMA) as transaction:
        _ = transaction.query(_LEDGER_SCHEMA).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        applied = _read_applied_revisions(transaction)
        _validate_revisions(migrations, applied)
        pending = migrations[len(applied) :]
        if direction == "down":
            pending = migrations[len(applied) - 1 : len(applied)] if applied else []
        for migration in pending:
            schema_path = migration
            if direction == "down":
                schema_path = migration.with_name(f"{migration.stem}.down.tql")
            if not schema_path.is_file():
                raise FileNotFoundError(
                    f"TypeDB migration file is missing {schema_path}"
                )
            _ = transaction.query(schema_path.read_text(encoding="utf-8")).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            _ = transaction.query(  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                _LEDGER_UPDATES[direction], given_rows=[{"revision": migration.stem}]
            ).resolve()
        transaction.commit()
    return [migration.stem for migration in pending]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply or revert TypeDB schema migrations"
    )
    _ = parser.add_argument("direction", choices=("up", "down"))
    args = parser.parse_args()
    direction = cast(Literal["up", "down"], args.direction)
    client = TypeDbClient()
    try:
        revisions = migrate(client, direction)
    finally:
        client.close()
    if revisions:
        action = "Applied" if direction == "up" else "Reverted"
        print(f"{action} TypeDB migration revisions {', '.join(revisions)}")
    else:
        print("TypeDB migration state is already current")


if __name__ == "__main__":
    main()
