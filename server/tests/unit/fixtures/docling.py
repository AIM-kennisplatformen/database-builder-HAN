import re
from collections.abc import Callable
from typing import cast
from unittest.mock import MagicMock, NonCallableMagicMock, create_autospec

import pytest
from docling.datamodel.base_models import ConversionStatus
from docling.datamodel.document import ConversionResult
from docling.document_converter import DocumentConverter
from docling_core.types.doc.document import DoclingDocument
from transformers import PreTrainedTokenizerBase

from infrastructure.documents.content_processor.docling import DoclingContentProcessor


@pytest.fixture(scope="module")
def tokenizer() -> MagicMock:
    def tokenize(text: str, **kwargs: object) -> list[str]:
        _ = kwargs
        return [match.group() for match in re.finditer(r"\w+|[^\w\s]", text)]

    tokenizer = cast(MagicMock, create_autospec(PreTrainedTokenizerBase, instance=True))
    tokenizer.get_vocab.return_value = {"a": 0, "b": 1}
    tokenizer.model_max_length = 1_000_000_000
    tokenizer.tokenize.side_effect = tokenize
    tokenizer.encode.side_effect = tokenize
    return tokenizer


@pytest.fixture(autouse=True)
def mock_pretrained_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
    tokenizer: MagicMock,
) -> None:
    monkeypatch.setattr(
        "infrastructure.documents.content_processor.chunker._pretrained_tokenizer",
        lambda: tokenizer,
    )


@pytest.fixture
def processor_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[
    [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
]:
    def build_processor(
        document: DoclingDocument | None = None,
    ) -> tuple[DoclingContentProcessor, NonCallableMagicMock]:
        converter = cast(
            NonCallableMagicMock,
            create_autospec(DocumentConverter, instance=True, spec_set=True),
        )
        converter.convert.return_value = create_autospec(
            ConversionResult,
            instance=True,
            spec_set=False,
            status=ConversionStatus.SUCCESS,
            document=document,
            errors=(),
        )
        monkeypatch.setattr(
            "infrastructure.documents.content_processor.docling._build_document_converter",
            lambda: converter,
        )
        return DoclingContentProcessor(), converter

    return build_processor
