"""Execute TypeQL templates with typed runtime input rows."""

from collections.abc import Iterator, Mapping, Sequence
from typing import cast

from typedb.api.answer.concept_row import ConceptRow
from typedb.driver import Transaction


def execute(
    transaction: Transaction,
    query: str,
    given_rows: Sequence[Mapping[str, object]] | None = None,
) -> None:
    parameters = [dict(row) for row in given_rows] if given_rows is not None else None
    _ = transaction.query(query, given_rows=parameters).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]


def rows(
    transaction: Transaction,
    query: str,
    given_rows: Sequence[Mapping[str, object]] | None = None,
) -> Iterator[ConceptRow]:
    parameters = [dict(row) for row in given_rows] if given_rows is not None else None
    answer = transaction.query(query, given_rows=parameters).resolve()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return cast(Iterator[ConceptRow], cast(object, answer.as_concept_rows()))  # pyright: ignore[reportUnknownMemberType]
