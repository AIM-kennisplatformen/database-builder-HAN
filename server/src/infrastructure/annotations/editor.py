"""Resolve an annotation editor through the same Microsoft identity as employee sync."""

from datetime import datetime

from typedb.common.datetime import Datetime
from typedb.driver import Transaction

from infrastructure.shared.typedb.graph_ids import stable_graph_id
from infrastructure.shared.typedb.query import execute, rows


def ensure_annotation_editor(transaction: Transaction, graph_id: str) -> str:
    row = next(
        rows(
            transaction,
            """given $graph_id: string;
            match $account isa account_link_microsoft, has external_id_microsoft == $graph_id,
              links (microsoft_subject: $person);
            $person has person_id $id;
            select $id;""",
            [{"graph_id": graph_id}],
        ),
        None,
    )
    if row is not None:
        identifier = row.get("id")
        if identifier is None:
            raise RuntimeError("Microsoft association has no person identifier")
        return identifier.as_attribute().get_string()

    person_id = stable_graph_id("person", "microsoft_graph", graph_id)
    execute(
        transaction,
        """given $person_id: string, $graph_id: string, $association: string;
        put $person isa person, has person_id == $person_id;
        insert $person has provenance_id == $person_id;
        $account isa account_link_microsoft, has external_id_microsoft == $graph_id,
          has provenance_id == $association, links (microsoft_subject: $person);""",
        [
            {
                "person_id": person_id,
                "graph_id": graph_id,
                "association": stable_graph_id(
                    "account_link_microsoft", person_id, graph_id
                ),
            }
        ],
    )
    return person_id


def to_annotation_timestamp(value: datetime) -> Datetime:
    return Datetime(
        int(value.replace(microsecond=0).timestamp()),
        value.microsecond * 1_000,
        offset_seconds=0,
        tz_adjust_timestamp=True,
    )
