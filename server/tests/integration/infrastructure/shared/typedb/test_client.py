from contextlib import closing
from threading import get_ident

import pytest
from typedb.driver import Transaction, TransactionType

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute, rows


@pytest.mark.anyio
async def test_typedb_transaction_runs_callback_on_worker(
    _reset_typedb: None,
) -> None:
    event_loop_thread = get_ident()

    def read_people(transaction: Transaction) -> tuple[int, list[str]]:
        identifiers: list[str] = []
        for row in rows(
            transaction, "match $person isa person, has person_id $id; select $id;"
        ):
            identifier = row.get("id")
            assert identifier is not None
            identifiers.append(identifier.as_attribute().get_string())
        return get_ident(), identifiers

    with closing(TypeDbClient()) as typedb_client:
        worker_thread, identifiers = await typedb_client.transaction(
            TransactionType.READ, read_people
        )

    assert worker_thread != event_loop_thread
    assert identifiers == []


@pytest.mark.anyio
async def test_typedb_transaction_rolls_back_callback_failure(
    _reset_typedb: None,
) -> None:
    def fail_after_insert(transaction: Transaction) -> None:
        execute(
            transaction,
            'insert $person isa person, has person_id "rollback-person";',
        )
        raise RuntimeError("Synthetic callback failure")

    def read_people(transaction: Transaction) -> int:
        return len(list(rows(transaction, "match $person isa person; select $person;")))

    with closing(TypeDbClient()) as typedb_client:
        with pytest.raises(RuntimeError, match="Synthetic callback failure"):
            await typedb_client.transaction(TransactionType.WRITE, fail_after_insert)
        assert await typedb_client.transaction(TransactionType.READ, read_people) == 0
