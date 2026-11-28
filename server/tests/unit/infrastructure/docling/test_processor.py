import re
from collections.abc import Generator
from typing import Any, cast
from unittest.mock import Mock

import pytest
from docling.datamodel.base_models import ConversionStatus
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.line_chunker import LineBasedTokenChunker
from docling_core.types.doc.base import BoundingBox
from docling_core.types.doc.common.reference import ProvenanceItem
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.table.table_data import TableCell, TableData
from docling_core.types.doc.labels import DocItemLabel, GroupLabel
from transformers import AutoTokenizer, PreTrainedTokenizerBase

from domain.models.documents.content_preparation import (
    ProseSection,
    SourceFile,
    TableSection,
)
from infrastructure.docling import chunker as chunker_module
from infrastructure.docling import processor as processor_module
from infrastructure.docling.processor import DoclingContentProcessor


@pytest.fixture(scope="module")
def tokenizer_download() -> Generator[Mock]:
    def tokenize(text: str, **kwargs: object) -> list[str]:
        _ = kwargs
        return re.findall(r"\w+|[^\w\s]", text)

    tokenizer = Mock(spec=PreTrainedTokenizerBase)
    tokenizer.tokenize.side_effect = tokenize
    tokenizer.encode.side_effect = tokenize
    download = Mock(return_value=tokenizer)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(AutoTokenizer, "from_pretrained", download)
        yield download


def _processor(
    monkeypatch: pytest.MonkeyPatch,
    document: DoclingDocument | None = None,
) -> tuple[DoclingContentProcessor, Mock]:
    converter = Mock()
    converter.convert.return_value = Mock(
        status=ConversionStatus.SUCCESS,
        document=document,
        errors=(),
    )
    monkeypatch.setattr(
        processor_module,
        "DocumentConverter",
        Mock(return_value=converter),
    )
    return DoclingContentProcessor(), converter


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


@pytest.mark.anyio
@pytest.mark.parametrize("extension", ["xlsx", "docx", "pdf", "md"])
async def test_processor_keeps_each_table_row_whole_in_source_order(
    extension: str,
    monkeypatch: pytest.MonkeyPatch,
    tokenizer_download: Mock,
) -> None:
    long_cell = "oversized " * 100
    document = _document_with_table(
        sheet_name="Summary" if extension == "xlsx" else None,
        long_cell=long_cell,
    )
    if extension == "md":
        processor = DoclingContentProcessor()
        converter = None
    else:
        processor, converter = _processor(monkeypatch, document)
    source = SourceFile(
        f"annual-report.{extension}",
        _markdown_with_table(long_cell) if extension == "md" else b"source",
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
    expected_page = None if extension == "md" else 4
    assert all(chunk.page_number == expected_page for chunk in table_chunks)
    assert table_chunks[0].sheet_name == ("Summary" if extension == "xlsx" else None)
    assert tokenizer_download.return_value.model_max_length == 1_000_000_000
    data_rows = [
        line
        for chunk in table_chunks
        for line in chunk.markdown.splitlines()
        if line.startswith("|") and "---" not in line and "Region" not in line
    ]
    assert len(data_rows) == 2
    if converter is not None:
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
    tokenizer_download.assert_called_once_with("sentence-transformers/all-MiniLM-L6-v2")


@pytest.mark.anyio
async def test_non_xlsx_prose_uses_native_hybrid_chunker(
    monkeypatch: pytest.MonkeyPatch,
    tokenizer_download: Mock,
) -> None:
    document = DoclingDocument(name="guide.docx")
    document.add_heading("Guide", level=1)
    document.add_text(
        label=DocItemLabel.TEXT,
        text="First sentence. Second sentence. Third sentence. Fourth sentence.",
    )
    processor, _ = _processor(monkeypatch, document)
    hybrid_chunker = Mock(side_effect=HybridChunker)
    monkeypatch.setattr(chunker_module, "HybridChunker", cast(Any, hybrid_chunker))

    processed = await processor.process(SourceFile("guide.docx", b"docx"), 8)

    hybrid_chunker.assert_called_once()
    assert len(processed.chunks) > 1
    assert all("Guide" in chunk.markdown for chunk in processed.chunks)
    assert all(chunk.token_count <= 8 for chunk in processed.chunks)
    tokenizer_download.assert_called_once()


@pytest.mark.anyio
async def test_adjacent_docx_prose_items_share_a_chunk_budget(
    monkeypatch: pytest.MonkeyPatch,
    tokenizer_download: Mock,
) -> None:
    document = DoclingDocument(name="roadmap.docx")
    document.add_heading("Inleiding", level=1)
    document.add_text(label=DocItemLabel.TEXT, text="Een")
    document.add_text(label=DocItemLabel.TEXT, text="roadmap,")
    document.add_text(
        label=DocItemLabel.TEXT,
        text="opgesteld in samenwerking met IM en HAN ICT services.",
    )
    processor, _ = _processor(monkeypatch, document)

    processed = await processor.process(SourceFile("roadmap.docx", b"docx"), 32)

    prose_chunks = [chunk for chunk in processed.chunks if "Een" in chunk.markdown]
    assert len(prose_chunks) == 1
    assert "roadmap," in prose_chunks[0].markdown
    assert "opgesteld in samenwerking" in prose_chunks[0].markdown
    assert all(chunk.token_count <= 32 for chunk in processed.chunks)
    assert all("Inleiding" in chunk.markdown for chunk in processed.chunks)
    tokenizer_download.assert_called_once()


@pytest.mark.anyio
async def test_xlsx_prose_uses_native_line_chunker_with_repeated_context(
    monkeypatch: pytest.MonkeyPatch,
    tokenizer_download: Mock,
) -> None:
    document = DoclingDocument(name="rates.xlsx")
    sheet = document.add_group(label=GroupLabel.SHEET, name="Rates")
    document.add_heading("Annual report", level=1, parent=sheet)
    document.add_text(
        label=DocItemLabel.TEXT,
        text="\n".join(f"Region {index} revenue amount" for index in range(12)),
        parent=sheet,
    )
    processor, _ = _processor(monkeypatch, document)
    line_chunker = Mock(side_effect=LineBasedTokenChunker)
    monkeypatch.setattr(
        chunker_module, "LineBasedTokenChunker", cast(Any, line_chunker)
    )

    processed = await processor.process(SourceFile("rates.xlsx", b"xlsx"), 12)

    assert line_chunker.call_count >= 2
    assert len(processed.chunks) > 1
    assert all("Annual report" in chunk.markdown for chunk in processed.chunks)
    assert all(chunk.sheet_name == "Rates" for chunk in processed.chunks)
    assert all(chunk.token_count <= 12 for chunk in processed.chunks)
    assert all(chunk.markdown.strip() != "Annual report" for chunk in processed.chunks)
    tokenizer_download.assert_called_once()


@pytest.mark.anyio
async def test_text_and_markdown_normalization_is_local_and_context_aware(
    tokenizer_download: Mock,
) -> None:
    processor = DoclingContentProcessor()

    markdown = await processor.process(
        SourceFile("guide.md", b"# Guide\n\nA paragraph."), 32
    )
    text = await processor.process(SourceFile("notes.txt", b"Plain UTF-8 text."), 32)

    assert "Guide" in markdown.chunks[0].markdown
    assert "A paragraph." in markdown.chunks[0].markdown
    assert text.chunks[0].markdown == "Plain UTF-8 text."
    assert any("Guide" in chunk.markdown for chunk in markdown.chunks)
    assert tokenizer_download.called


@pytest.mark.anyio
async def test_failed_document_conversion_includes_filename_and_converter_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor, converter = _processor(monkeypatch)
    converter.convert.return_value = Mock(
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
async def test_markdown_keeps_fenced_table_syntax_as_prose_and_escaped_table_cells(
    tokenizer_download: Mock,
) -> None:
    processor = DoclingContentProcessor()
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
    tokenizer_download.assert_called_once()


@pytest.mark.anyio
async def test_markdown_headings_supply_context_and_later_h1_resets_it(
    tokenizer_download: Mock,
) -> None:
    processor = DoclingContentProcessor()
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
    tokenizer_download.assert_called_once()


@pytest.mark.anyio
async def test_markdown_title_only_is_searchable_and_empty_markdown_fails() -> None:
    processor = DoclingContentProcessor()

    title_only = await processor.process(SourceFile("title.md", b"# Only title"), 64)
    assert len(title_only.chunks) == 1
    assert "Only title" in title_only.chunks[0].markdown

    empty_source = SourceFile("empty.md", b"\xef\xbb\xbf  \n")
    with pytest.raises(ValueError, match="No readable text or tables found"):
        await processor.process(empty_source, 64)


@pytest.mark.anyio
async def test_markdown_literal_and_fenced_hashes_remain_prose() -> None:
    processor = DoclingContentProcessor()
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
