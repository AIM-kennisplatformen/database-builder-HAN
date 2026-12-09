from contextlib import closing

import httpx
import pytest
from typedb.driver import TransactionType

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.default_cassette("current_operator.yaml"),
    pytest.mark.vcr("annotation_entity_membership.yaml"),
]


@pytest.fixture
def search_graph(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            """insert
                $person isa person, has person_id "person-1", has display_name "Ada Lovelace",
                    has given_name "Ada", has surname "Lovelace";
                $second isa person, has person_id "person-2", has given_name "Grace", has surname "Hopper";
                $project isa project, has project_id_manual "project-1", has project_name "River survey";
                $other isa project, has project_id_ubwfris "project-2", has project_name "River works";
                $topic isa topic, has topic_name "Data + design";
                $organization isa department, has provenance_id "department-1", has organization_name "River lab";
                $person_card isa contact_card, has provenance_id "card-person", has mail "private@example.org", has phone "12345";
                $project_card isa contact_card, has provenance_id "card-project", has mail "project-private@example.org";
                $organization_card isa contact_card, has provenance_id "card-organization", has phone "private-phone";
                (information: $person_card, contactable: $person) isa contact_channel;
                (information: $project_card, contactable: $project) isa contact_channel;
                (information: $organization_card, contactable: $organization) isa contact_channel;""",
        )
        transaction.commit()


@pytest.mark.parametrize(
    ("kind", "term", "entity_id", "label"),
    [
        ("person", "  ADA  ", "person-1", "Ada Lovelace"),
        ("person", "grace hopper", "person-2", "Grace Hopper"),
        ("project", "river", "project-1", "River survey"),
        ("topic", "+", "Data + design", "Data + design"),
        ("organization", "lab", "department-1", "River lab"),
        ("contact_card", "ada", "card-person", "Ada Lovelace"),
        ("contact_card", "survey", "card-project", "River survey"),
        ("contact_card", "lab", "card-organization", "River lab"),
    ],
)
async def test_lookup_returns_graph_reference_and_label(
    api_client: httpx.AsyncClient,
    search_graph: None,
    kind: str,
    term: str,
    entity_id: str,
    label: str,
) -> None:
    _ = search_graph
    response = await api_client.get(
        "/api/v1/documents/groups/group-1/annotation-entities",
        params={"kind": kind, "q": term, "limit": 1},
    )

    assert response.status_code == 200
    assert response.json() == [
        {"kind": kind, "source": "graph", "id": entity_id, "label": label}
    ]


async def test_lookup_requires_group_membership(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get(
        "/api/v1/documents/groups/another-group/annotation-entities",
        params={"kind": "project", "q": "River"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "metadata.group_not_accessible"


async def test_contact_card_search_does_not_match_private_contact_details(
    api_client: httpx.AsyncClient, search_graph: None
) -> None:
    _ = search_graph
    response = await api_client.get(
        "/api/v1/documents/groups/group-1/annotation-entities",
        params={"kind": "contact_card", "q": "private@example.org"},
    )

    assert response.status_code == 200
    assert response.json() == []
