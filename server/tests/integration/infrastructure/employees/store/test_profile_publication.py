import asyncio
from contextlib import closing

import pytest
from psycopg_pool import AsyncConnectionPool
from typedb.driver import TransactionType

from domain.models.employee import Employee
from domain.ports.employees.store import EmployeeSyncCounts
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    add_records,
)
from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute, rows


@pytest.mark.anyio
async def test_employee_publication_keeps_event_loop_responsive(
    _reset_typedb: None,
    postgres_pool: AsyncConnectionPool,
) -> None:
    employee = Employee(id="responsive-publication", display_name="Synthetic Employee")
    publication_yielded = asyncio.Event()
    asyncio.get_running_loop().call_soon(publication_yielded.set)

    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, postgres_pool)
        profiles = EmployeeProfilePublicationTypeDb(
            typedb_client, postgres_pool, directory
        )
        provenance: list[GraphProvenanceRecord] = []
        counts = await profiles.publish_employees([employee], provenance)

        assert publication_yielded.is_set()
        assert counts == EmployeeSyncCounts(created=1, updated=0, unchanged=0)
        async with postgres_pool.connection() as connection:
            await add_records(connection, provenance)
        published = await directory.get_employee(employee.id)
        assert published is not None
        assert published.id == employee.id
        assert published.display_name == employee.display_name


@pytest.mark.anyio
async def test_employee_publication_preserves_person_contact_cards(
    _reset_typedb: None,
    postgres_pool: AsyncConnectionPool,
) -> None:
    first = Employee(id="contact-first", mail="shared@example.test")
    second = Employee(id="contact-second", mail="shared@example.test")
    contact_query = """match
        $identity isa microsoft_identity, has microsoft_identity_id $id;
        $association isa microsoft_association,
          links (microsoft_identity: $identity, microsoft_subject: $person);
        $contact isa contact_association, links (owner: $person, contact: $card);
        $card has mail $mail;
        select $id, $card, $mail;"""

    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, postgres_pool)
        profiles = EmployeeProfilePublicationTypeDb(
            typedb_client, postgres_pool, directory
        )
        provenance: list[GraphProvenanceRecord] = []
        assert await profiles.publish_employees(
            [first, second], provenance
        ) == EmployeeSyncCounts(created=2, updated=0, unchanged=0)
        async with postgres_pool.connection() as connection:
            await add_records(connection, provenance)
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            contacts = list(rows(transaction, contact_query))
            assert len(contacts) == 2
            original_cards: dict[str, str] = {}
            for contact in contacts:
                identifier = contact.get("id")
                card = contact.get("card")
                assert identifier is not None
                assert card is not None
                original_cards[identifier.as_attribute().get_string()] = (
                    card.as_entity().get_iid()
                )
            assert len(set(original_cards.values())) == 2

        with typedb_client.sync_transaction(TransactionType.WRITE) as transaction:
            execute(
                transaction,
                """given $id: string, $phone: string;
                match $identity isa microsoft_identity, has microsoft_identity_id == $id;
                (microsoft_identity: $identity, microsoft_subject: $person) isa microsoft_association;
                (owner: $person, contact: $card) isa contact_association;
                $card isa contact_card;
                insert $card has phone_number == $phone;""",
                [{"id": first.id, "phone": "+31 20 123 4567"}],
            )
            transaction.commit()

        updated = Employee(id=first.id, mail="updated@example.test")
        assert await profiles.publish_employees(
            [updated, second]
        ) == EmployeeSyncCounts(created=0, updated=1, unchanged=1)
        with typedb_client.sync_transaction(TransactionType.READ) as transaction:
            contacts = list(rows(transaction, contact_query))
            assert len(contacts) == 2
            published_mails: dict[str, str] = {}
            for contact in contacts:
                identifier = contact.get("id")
                card = contact.get("card")
                mail = contact.get("mail")
                assert identifier is not None
                assert card is not None
                assert mail is not None
                graph_id = identifier.as_attribute().get_string()
                assert card.as_entity().get_iid() == original_cards[graph_id]
                published_mails[graph_id] = mail.as_attribute().get_string()
            assert published_mails == {
                first.id: updated.mail,
                second.id: second.mail,
            }
            phones = list(
                rows(
                    transaction,
                    """given $id: string;
                    match $identity isa microsoft_identity, has microsoft_identity_id == $id;
                    (microsoft_identity: $identity, microsoft_subject: $person) isa microsoft_association;
                    (owner: $person, contact: $card) isa contact_association;
                    $card isa contact_card, has phone_number $phone;
                    select $phone;""",
                    [{"id": first.id}],
                )
            )
            assert len(phones) == 1
            phone = phones[0].get("phone")
            assert phone is not None
            assert phone.as_attribute().get_string() == "+31 20 123 4567"
