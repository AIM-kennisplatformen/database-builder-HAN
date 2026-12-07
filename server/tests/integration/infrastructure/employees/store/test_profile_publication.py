import asyncio
from contextlib import closing
from dataclasses import replace

import pytest
from psycopg_pool import AsyncConnectionPool
from typedb.driver import TransactionType

from domain.models.employee import (
    Employee,
    EmployeeSelfReportedDetails,
    EmploymentDetails,
)
from domain.ports.employees.store import EmployeeSyncCounts
from infrastructure.employees.directory import EmployeeDirectoryTypeDb
from infrastructure.employees.store.profile_publication import (
    EmployeeProfilePublicationTypeDb,
)
from infrastructure.shared.postgres.graph_provenance import (
    GraphProvenanceRecord,
    add_records,
    finalize_publication,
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
        $identity isa account_link_microsoft, has external_id_microsoft $id;
        $identity links (microsoft_subject: $person);
        $contact isa contact_channel, links (contactable: $person, information: $card);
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
                match $identity isa account_link_microsoft, has external_id_microsoft == $id;
                $identity links (microsoft_subject: $person);
                (contactable: $person, information: $card) isa contact_channel;
                $card isa contact_card;
                insert $card has phone == $phone;""",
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
                    match $identity isa account_link_microsoft, has external_id_microsoft == $id;
                    $identity links (microsoft_subject: $person);
                    (contactable: $person, information: $card) isa contact_channel;
                    $card isa contact_card, has phone $phone;
                    select $phone;""",
                    [{"id": first.id}],
                )
            )
            assert len(phones) == 1
            phone = phones[0].get("phone")
            assert phone is not None
            assert phone.as_attribute().get_string() == "+31 20 123 4567"


@pytest.mark.anyio
async def test_employee_publication_repeats_mixed_profiles_without_duplicate_facts(
    _reset_typedb: None,
    postgres_pool: AsyncConnectionPool,
) -> None:
    original = Employee(
        id="repeat-changed",
        display_name="Original Employee",
        given_name="Original",
        surname="Employee",
        mail="original@example.test",
        employment_details=EmploymentDetails("Example", "Research", "Researcher"),
        self_reported_details=EmployeeSelfReportedDetails(
            ["Python"], ["Teaching"], ["Research"]
        ),
        account_enabled=True,
    )
    unchanged = replace(original, id="repeat-unchanged")
    removed_details = replace(original, id="repeat-cleared")
    changed = replace(
        original,
        display_name="Updated Employee",
        given_name="Updated",
        mail="updated@example.test",
        employment_details=EmploymentDetails("Example", "Education", "Teacher"),
        self_reported_details=EmployeeSelfReportedDetails(
            ["TypeScript"], ["Coaching"], ["Education"]
        ),
        account_enabled=False,
    )
    cleared = Employee(
        id=removed_details.id,
        employment_details=EmploymentDetails(),
        self_reported_details=EmployeeSelfReportedDetails(),
    )
    created = replace(original, id="repeat-created")
    initial_profiles = [original, unchanged, removed_details]
    updated_profiles = [changed, unchanged, cleared, created]
    identity_query = """match
        $account isa account_link_microsoft, has external_id_microsoft $id,
          links (microsoft_subject: $person);
        select $id, $account, $person;"""

    with closing(TypeDbClient()) as typedb_client:
        directory = EmployeeDirectoryTypeDb(typedb_client, postgres_pool)
        publication = EmployeeProfilePublicationTypeDb(
            typedb_client, postgres_pool, directory
        )
        original_identities: dict[str, tuple[str, str]] = {}
        rounds = (
            (initial_profiles, EmployeeSyncCounts(created=3, updated=0, unchanged=0)),
            (updated_profiles, EmployeeSyncCounts(created=1, updated=2, unchanged=1)),
            (updated_profiles, EmployeeSyncCounts(created=0, updated=0, unchanged=4)),
        )
        for employees, expected_counts in rounds:
            provenance: list[GraphProvenanceRecord] = []
            assert (
                await publication.publish_employees(employees, provenance)
                == expected_counts
            )
            assert len(provenance) == len(set(provenance))
            async with postgres_pool.connection() as connection:
                await finalize_publication(connection, "employee.sync", provenance)
                cursor = await connection.execute(
                    """SELECT source_id, fact_type, fact_id FROM graph_provenance
                       WHERE source_type = 'microsoft_graph'"""
                )
                evidence = await cursor.fetchall()
            assert set(evidence) == {
                (record.source_id, record.fact_type, record.fact_id)
                for record in provenance
            }
            for employee in employees:
                assert await directory.get_employee(employee.id) == employee
            with typedb_client.sync_transaction(TransactionType.READ) as transaction:
                identities: dict[str, tuple[str, str]] = {}
                for row in rows(transaction, identity_query):
                    identifier, account, person = (
                        row.get("id"),
                        row.get("account"),
                        row.get("person"),
                    )
                    assert identifier is not None
                    assert account is not None
                    assert person is not None
                    graph_id = identifier.as_attribute().get_string()
                    assert graph_id not in identities
                    identities[graph_id] = (
                        person.as_entity().get_iid(),
                        account.as_relation().get_iid(),
                    )
                assert set(identities) == {employee.id for employee in employees}
                assert {
                    key: identities[key] for key in original_identities
                } == original_identities
                original_identities = identities
                for kind in ("person", "account_link_microsoft"):
                    assert len(
                        list(rows(transaction, f"match $fact isa {kind};"))
                    ) == len(employees)
                profiles_with_details = sum(
                    employee.mail is not None for employee in employees
                )
                for kind in (
                    "contact_card",
                    "contact_channel",
                    "employment",
                    "competency",
                    "responsibility",
                    "interest",
                ):
                    assert (
                        len(list(rows(transaction, f"match $fact isa {kind};")))
                        == profiles_with_details
                    ), kind
                for _, kind, fact_id in evidence:
                    assert (
                        len(
                            list(
                                rows(
                                    transaction,
                                    f"given $id: string; match $fact isa {kind}, has provenance_id == $id;",
                                    [{"id": fact_id}],
                                )
                            )
                        )
                        == 1
                    ), (kind, fact_id)
