import json
from contextlib import closing

import httpx
import pytest
from typedb.driver import TransactionType
from vcr.cassette import Cassette

from infrastructure.shared.typedb.client import TypeDbClient
from infrastructure.shared.typedb.query import execute

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.default_cassette("current_operator.yaml"),
]


@pytest.fixture
def document_search_graph(api_client: httpx.AsyncClient) -> None:
    _ = api_client
    documents = [
        (
            "channel-drive",
            "revoked",
            "A Research restricted.pdf",
            "A Research restricted",
        ),
        ("unlisted-drive", "private", "B Research private.pdf", "B Research private"),
        ("channel-drive", "allowed", "C Research notes.pdf", None),
        ("channel-drive", "outside-root", "A Scope private.pdf", "A Scope private"),
        ("channel-drive", "inside-root", "B Scope notes.pdf", "B Scope notes"),
    ]
    with (
        closing(TypeDbClient()) as client,
        client.sync_transaction(TransactionType.WRITE) as transaction,
    ):
        execute(
            transaction,
            """given $id: string, $drive: string, $item: string, $file_name: string;
            insert $document isa document, has document_id == $id,
              has drive_id == $drive, has item_id == $item,
              has file_name == $file_name;""",
            [
                {
                    "id": json.dumps([drive, item], separators=(",", ":")),
                    "drive": drive,
                    "item": item,
                    "file_name": file_name,
                }
                for drive, item, file_name, _title in documents
            ],
        )
        execute(
            transaction,
            """given $id: string, $title: string;
            match $document isa document, has document_id == $id;
            insert $document has title == $title;""",
            [
                {"id": json.dumps([drive, item], separators=(",", ":")), "title": title}
                for drive, item, _file_name, title in documents
                if title is not None
            ],
        )
        transaction.commit()


@pytest.mark.parametrize(
    ("term", "item_id", "label"),
    [
        pytest.param(
            "Research",
            "allowed",
            "C Research notes.pdf",
            marks=pytest.mark.vcr("annotation_document_search_revoked.yaml"),
            id="revoked-first-unlisted-drive-and-filename-fallback",
        ),
        pytest.param(
            "Scope",
            "inside-root",
            "B Scope notes",
            marks=pytest.mark.vcr("annotation_document_search_channel_scope.yaml"),
            id="outside-channel-root-first",
        ),
    ],
)
async def test_document_search_applies_live_access_before_limit(
    api_client: httpx.AsyncClient,
    document_search_graph: None,
    vcr: Cassette,
    term: str,
    item_id: str,
    label: str,
) -> None:
    _ = document_search_graph
    response = await api_client.get(
        "/api/v1/documents/groups/group-1/annotation-entities",
        params={"kind": "document", "q": term, "limit": 1},
    )

    assert response.status_code == 200
    assert response.json() == [
        {
            "kind": "document",
            "source": "graph",
            "id": json.dumps(["channel-drive", item_id], separators=(",", ":")),
            "label": label,
        }
    ]
    assert vcr.all_played
