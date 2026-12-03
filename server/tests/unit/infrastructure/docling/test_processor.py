import re
from collections.abc import Callable
from threading import get_ident
from unittest.mock import NonCallableMagicMock, create_autospec

import pytest
from docling.datamodel.base_models import ConversionStatus
from docling.datamodel.document import ConversionResult
from docling.document_converter import DocumentConverter
from docling_core.types.doc.base import BoundingBox
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.table.table_data import TableCell, TableData
from docling_core.types.doc.labels import DocItemLabel, GroupLabel
from transformers import PreTrainedTokenizerBase

from domain.models.documents.content_preparation import (
    ProseSection,
    SourceFile,
    TableSection,
)
from infrastructure.documents.content_processor.docling import DoclingContentProcessor
from infrastructure.documents.content_processor.normalization import normalize_source


@pytest.fixture(scope="module")
def tokenizer() -> NonCallableMagicMock:
    def tokenize(text: str, **kwargs: object) -> list[str]:
        _ = kwargs
        return re.findall(r"\w+|[^\w\s]", text)

    tokenizer = create_autospec(PreTrainedTokenizerBase, instance=True)
    tokenizer.get_vocab.return_value = {"a": 0, "b": 1}
    tokenizer.model_max_length = 1_000_000_000
    tokenizer.tokenize.side_effect = tokenize
    tokenizer.encode.side_effect = tokenize
    return tokenizer


@pytest.fixture(autouse=True)
def mock_pretrained_tokenizer(
    monkeypatch: pytest.MonkeyPatch,
    tokenizer: NonCallableMagicMock,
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
        converter = create_autospec(DocumentConverter, instance=True, spec_set=True)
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


def _document_with_table(*, sheet_name: str | None, long_cell: str) -> DoclingDocument:
    document = DoclingDocument(name="annual-report")
    parent = (
        document.add_group(label=GroupLabel.SHEET, name=sheet_name)
        if sheet_name is not None
        else None
    )
    document.add_heading("Annual report", level=1, parent=parent)
    document.add_text(
        label=DocItemLabel.TEXT,
        text="Before the table.",
        parent=parent,
    )
    values = (
        ("Region", "Value"),
        ("North", "10"),
        (long_cell, "20"),
    )
    grid = [
        [
            TableCell(
                text=value,
                start_row_offset_idx=row_index,
                end_row_offset_idx=row_index + 1,
                start_col_offset_idx=column_index,
                end_col_offset_idx=column_index + 1,
                column_header=row_index == 0,
            )
            for column_index, value in enumerate(row)
        ]
        for row_index, row in enumerate(values)
    ]
    document.add_table(
        TableData.model_validate(
            {
                "table_cells": [cell for row in grid for cell in row],
                "grid": grid,
                "num_rows": len(values),
                "num_cols": len(values[0]),
            }
        ),
        parent=parent,
        prov=ProvenanceItem(
            page_no=4,
            bbox=BoundingBox(l=0, t=0, r=10, b=10),
            charspan=(0, 0),
        ),
    )
    document.add_text(
        label=DocItemLabel.TEXT,
        text="After the table.",
        parent=parent,
    )
    return document


def _markdown_with_table(long_cell: str) -> bytes:
    return (
        "# Annual report\n\n"
        "Before the table.\n\n"
        "| Region | Value |\n| --- | --- |\n"
        f"| North | 10 |\n| {long_cell} | 20 |\n\n"
        "After the table."
    ).encode()


def _build_markdown_processor() -> DoclingContentProcessor:
    return DoclingContentProcessor()


@pytest.mark.anyio
async def test_processor_normalizes_source_on_worker_thread(
    monkeypatch: pytest.MonkeyPatch,
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    processor, converter = processor_factory(None)
    source = SourceFile("guide.docx", b"synthetic document")
    event_loop_thread = get_ident()
    normalization_threads: list[int] = []

    def normalize(
        source: SourceFile, converter: DocumentConverter
    ) -> tuple[ProseSection, ...]:
        _ = source, converter
        normalization_threads.append(get_ident())
        return (ProseSection(filename=source.filename, markdown="Synthetic text."),)

    normalizer = create_autospec(normalize_source, side_effect=normalize, spec_set=True)
    monkeypatch.setattr(
        "infrastructure.documents.content_processor.docling.normalize_source",
        normalizer,
    )

    processed = await processor.process(source, 32)

    normalizer.assert_called_once_with(source, converter)
    assert len(normalization_threads) == 1
    assert normalization_threads[0] != event_loop_thread
    assert processed.chunks[0].markdown == "Synthetic text."


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("extension", "sheet_name"),
    [("xlsx", "Summary"), ("docx", None), ("pdf", None)],
)
async def test_processor_keeps_each_table_row_whole_in_source_order(
    extension: str,
    sheet_name: str | None,
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    long_cell = "oversized " * 100
    document = _document_with_table(
        sheet_name=sheet_name,
        long_cell=long_cell,
    )
    processor, converter = processor_factory(document)
    source = SourceFile(
        f"annual-report.{extension}",
        b"source",
    )

    processed = await processor.process(source, max_tokens=24)

    assert any(isinstance(section, ProseSection) for section in processed.sections)
    table_sections = tuple(
        section for section in processed.sections if isinstance(section, TableSection)
    )
    assert len(table_sections) == 1
    assert table_sections[0].table_headers == ("Region", "Value")
    assert len(table_sections[0].table_rows) == 2

    table_chunks = [
        chunk for chunk in processed.chunks if chunk.metadata.get("is_table_row")
    ]
    assert len(table_chunks) == 2
    assert all("# Annual report" in chunk.markdown for chunk in table_chunks)
    assert all("| Region | Value |" in chunk.markdown for chunk in table_chunks)
    assert "| North | 10 |" in table_chunks[0].markdown
    assert long_cell.strip() in table_chunks[1].markdown
    assert table_chunks[1].token_count > 24
    assert all(chunk.filename == source.filename for chunk in table_chunks)
    assert all(chunk.page_number == 4 for chunk in table_chunks)
    assert table_chunks[0].sheet_name == sheet_name
    data_rows = [
        line
        for chunk in table_chunks
        for line in chunk.markdown.splitlines()
        if line.startswith("|") and "---" not in line and "Region" not in line
    ]
    assert len(data_rows) == 2
    converter.convert.assert_called_once()

    before = next(
        i
        for i, chunk in enumerate(processed.chunks)
        if "Before the table" in chunk.markdown
    )
    first_row = processed.chunks.index(table_chunks[0])
    second_row = processed.chunks.index(table_chunks[1])
    after = next(
        i
        for i, chunk in enumerate(processed.chunks)
        if "After the table" in chunk.markdown
    )
    assert before < first_row < second_row < after
    assert not any(
        "Before the table" in chunk.markdown and "After the table" in chunk.markdown
        for chunk in processed.chunks
    )


@pytest.mark.anyio
async def test_markdown_processor_keeps_each_table_row_whole_in_source_order() -> None:
    long_cell = "oversized " * 100
    processor = _build_markdown_processor()
    source = SourceFile("annual-report.md", _markdown_with_table(long_cell))

    processed = await processor.process(source, max_tokens=24)

    assert any(isinstance(section, ProseSection) for section in processed.sections)
    table_sections = tuple(
        section for section in processed.sections if isinstance(section, TableSection)
    )
    assert len(table_sections) == 1
    assert table_sections[0].table_headers == ("Region", "Value")
    assert len(table_sections[0].table_rows) == 2
    table_chunks = [
        chunk for chunk in processed.chunks if chunk.metadata.get("is_table_row")
    ]
    assert len(table_chunks) == 2
    assert all("# Annual report" in chunk.markdown for chunk in table_chunks)
    assert all("| Region | Value |" in chunk.markdown for chunk in table_chunks)
    assert "| North | 10 |" in table_chunks[0].markdown
    assert long_cell.strip() in table_chunks[1].markdown
    assert table_chunks[1].token_count > 24
    assert all(chunk.filename == source.filename for chunk in table_chunks)
    assert all(chunk.page_number is None for chunk in table_chunks)


@pytest.mark.anyio
async def test_non_xlsx_prose_uses_native_hybrid_chunker(
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    document = DoclingDocument(name="guide.docx")
    document.add_heading("Guide", level=1)
    document.add_text(
        label=DocItemLabel.TEXT,
        text="First sentence. Second sentence. Third sentence. Fourth sentence.",
    )
    processor, _ = processor_factory(document)
    processed = await processor.process(SourceFile("guide.docx", b"docx"), 8)

    assert len(processed.chunks) > 1
    assert all("Guide" in chunk.markdown for chunk in processed.chunks)
    assert all(chunk.token_count <= 8 for chunk in processed.chunks)


@pytest.mark.anyio
async def test_adjacent_docx_prose_items_share_a_chunk_budget(
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    document = DoclingDocument(name="roadmap.docx")
    document.add_heading("Inleiding", level=1)
    document.add_text(label=DocItemLabel.TEXT, text="Een")
    document.add_text(label=DocItemLabel.TEXT, text="roadmap,")
    document.add_text(
        label=DocItemLabel.TEXT,
        text="opgesteld in samenwerking met IM en HAN ICT services.",
    )
    processor, _ = processor_factory(document)

    processed = await processor.process(SourceFile("roadmap.docx", b"docx"), 32)

    prose_chunks = [chunk for chunk in processed.chunks if "Een" in chunk.markdown]
    assert len(prose_chunks) == 1
    assert "roadmap," in prose_chunks[0].markdown
    assert "opgesteld in samenwerking" in prose_chunks[0].markdown
    assert all(chunk.token_count <= 32 for chunk in processed.chunks)
    assert all("Inleiding" in chunk.markdown for chunk in processed.chunks)


@pytest.mark.anyio
async def test_xlsx_prose_uses_line_chunking_with_repeated_context(
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    document = DoclingDocument(name="rates.xlsx")
    sheet = document.add_group(label=GroupLabel.SHEET, name="Rates")
    document.add_heading("Annual report", level=1, parent=sheet)
    document.add_text(
        label=DocItemLabel.TEXT,
        text="\n".join(f"Region {index} revenue amount" for index in range(12)),
        parent=sheet,
    )
    processor, _ = processor_factory(document)
    processed = await processor.process(SourceFile("rates.xlsx", b"xlsx"), 12)

    assert len(processed.chunks) > 1
    assert all("Annual report" in chunk.markdown for chunk in processed.chunks)
    assert all(chunk.sheet_name == "Rates" for chunk in processed.chunks)
    assert all(chunk.token_count <= 12 for chunk in processed.chunks)
    assert all(chunk.markdown.strip() != "Annual report" for chunk in processed.chunks)


@pytest.mark.anyio
async def test_text_and_markdown_normalization_is_local_and_context_aware() -> None:
    processor = _build_markdown_processor()

    markdown = await processor.process(
        SourceFile("guide.md", b"# Guide\n\nA paragraph."), 32
    )
    text = await processor.process(SourceFile("notes.txt", b"Plain UTF-8 text."), 32)

    assert "Guide" in markdown.chunks[0].markdown
    assert "A paragraph." in markdown.chunks[0].markdown
    assert text.chunks[0].markdown == "Plain UTF-8 text."
    assert any("Guide" in chunk.markdown for chunk in markdown.chunks)


@pytest.mark.anyio
async def test_failed_document_conversion_includes_filename_and_converter_errors(
    processor_factory: Callable[
        [DoclingDocument | None], tuple[DoclingContentProcessor, NonCallableMagicMock]
    ],
) -> None:
    processor, converter = processor_factory(None)
    converter.convert.return_value = create_autospec(
        ConversionResult,
        instance=True,
        spec_set=False,
        status=ConversionStatus.FAILURE,
        document=None,
        errors=("document could not be parsed",),
    )
    source = SourceFile("guide.docx", b"invalid docx")

    with pytest.raises(
        ValueError,
        match="Could not convert guide.docx: document could not be parsed",
    ):
        await processor.process(source, 32)


@pytest.mark.anyio
async def test_markdown_keeps_fenced_table_syntax_as_prose_and_escaped_table_cells() -> (
    None
):
    processor = _build_markdown_processor()
    source = SourceFile(
        "guide.md",
        (
            b"# Guide\n\n"
            b"```markdown\n"
            b"| Example | Value |\n"
            b"| --- | --- |\n"
            b"| literal | table |\n"
            b"```\n\n"
            b"| Name | Notes |\n"
            b"| --- | --- |\n"
            b"| Alice | left \\| right |"
        ),
    )

    processed = await processor.process(source, max_tokens=64)

    table_chunks = [
        chunk for chunk in processed.chunks if chunk.metadata.get("is_table_row")
    ]
    prose = "\n".join(
        chunk.markdown
        for chunk in processed.chunks
        if not chunk.metadata.get("is_table_row")
    )
    assert len(table_chunks) == 1
    assert "| Example | Value |" in prose
    assert "| literal | table |" in prose
    assert "Guide" in table_chunks[0].markdown
    assert "| Name | Notes |" in table_chunks[0].markdown
    assert "Alice" in table_chunks[0].markdown
    assert r"left \| right" in table_chunks[0].markdown


@pytest.mark.anyio
async def test_markdown_headings_supply_context_and_later_h1_resets_it() -> None:
    processor = _build_markdown_processor()
    source = SourceFile(
        "guide.md",
        (
            b"# Guide\n\nIntro.\n\n## Details\n\n### More\n\nNested text.\n\n"
            b"# Second\n\nFinal text."
        ),
    )

    processed = await processor.process(source, max_tokens=128)

    intro = next(chunk for chunk in processed.chunks if "Intro." in chunk.markdown)
    nested = next(
        chunk for chunk in processed.chunks if "Nested text." in chunk.markdown
    )
    final = next(chunk for chunk in processed.chunks if "Final text." in chunk.markdown)
    assert "Guide" in intro.markdown
    assert all(title in nested.markdown for title in ("Guide", "Details", "More"))
    assert "Second" in final.markdown
    assert "Guide" not in final.markdown


@pytest.mark.anyio
async def test_markdown_title_only_is_searchable_and_empty_markdown_fails() -> None:
    processor = _build_markdown_processor()

    title_only = await processor.process(SourceFile("title.md", b"# Only title"), 64)
    assert len(title_only.chunks) == 1
    assert "Only title" in title_only.chunks[0].markdown

    empty_source = SourceFile("empty.md", b"\xef\xbb\xbf  \n")
    with pytest.raises(ValueError, match="No readable text or tables found"):
        await processor.process(empty_source, 64)


@pytest.mark.anyio
async def test_markdown_literal_and_fenced_hashes_remain_prose() -> None:
    processor = _build_markdown_processor()
    source = SourceFile(
        "literal.md",
        b"#not heading\n\n```md\n# fenced text\n```\n\nAfter code.",
    )

    processed = await processor.process(source, 128)

    prose = "\n".join(chunk.markdown for chunk in processed.chunks)
    assert "#not heading" in prose
    assert "fenced text" in prose
    assert "After code." in prose
    assert prose.index("#not heading") < prose.index("fenced text")
    assert prose.index("fenced text") < prose.index("After code.")
    assert not any(
        chunk.markdown.lstrip().startswith("# #not heading")
        for chunk in processed.chunks
    )
