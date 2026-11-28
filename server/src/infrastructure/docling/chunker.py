"""Use Docling chunkers for prose and individually isolated table rows."""

from functools import lru_cache
from typing import cast

from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingSerializerProvider,
)
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.line_chunker import LineBasedTokenChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.labels import DocItemLabel
from transformers import AutoTokenizer, PreTrainedTokenizerBase

from domain.models.documents.content_preparation import (
    DocumentSection,
    PreparedChunk,
    ProseSection,
    TableSection,
)


def chunk_sections(
    sections: tuple[DocumentSection, ...],
    max_tokens: int,
    *,
    use_line_chunker: bool = False,
) -> tuple[PreparedChunk, ...]:
    """Chunk normalized sections in reading order with table row isolation."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    tokenizer = HuggingFaceTokenizer(
        tokenizer=_pretrained_tokenizer(), max_tokens=max_tokens
    )
    line_chunker = LineBasedTokenChunker(
        tokenizer=tokenizer,
        max_tokens_override=max_tokens,
        prefix="",
        omit_prefix_on_overflow=False,
        serializer_provider=ChunkingSerializerProvider(),
    )
    hybrid_chunker = HybridChunker(
        tokenizer=tokenizer,
        merge_peers=False,
        always_emit_headings=True,
        serializer_provider=ChunkingSerializerProvider(),
    )
    chunks: list[PreparedChunk] = []
    for section in sections:
        if type(section) is TableSection:
            chunks.extend(_chunk_table_rows(section, tokenizer))
        elif type(section) is ProseSection and use_line_chunker:
            chunks.extend(_chunk_xlsx_prose(section, line_chunker, tokenizer))
        elif type(section) is ProseSection:
            chunks.extend(_chunk_prose(section, hybrid_chunker, tokenizer))
        else:
            raise TypeError(f"Unsupported document section: {type(section).__name__}")
    return tuple(chunks)


def _chunk_table_rows(
    section: TableSection,
    tokenizer: HuggingFaceTokenizer,
) -> list[PreparedChunk]:
    headers = _complete_headers(section)
    heading = _heading_prefix(section.headings)
    chunks: list[PreparedChunk] = []
    for row in section.table_rows:
        markdown = _format_table_row(heading, headers, row)
        chunks.append(
            PreparedChunk(
                markdown=markdown,
                token_count=tokenizer.count_tokens(markdown),
                filename=section.filename,
                page_number=section.page_number,
                sheet_name=section.sheet_name,
                metadata={"is_table_row": True},
            )
        )
    return chunks


def _chunk_prose(
    section: ProseSection,
    chunker: HybridChunker,
    tokenizer: HuggingFaceTokenizer,
) -> list[PreparedChunk]:
    if not section.markdown.strip():
        return []
    document = _prose_document(section)
    chunks: list[PreparedChunk] = []
    for chunk in chunker.chunk(document):
        markdown = chunker.contextualize(chunk)
        chunks.append(
            PreparedChunk(
                markdown=markdown,
                token_count=tokenizer.count_tokens(markdown),
                filename=section.filename,
                page_number=section.page_number,
                sheet_name=section.sheet_name,
            )
        )
    return chunks


def _chunk_xlsx_prose(
    section: ProseSection,
    chunker: LineBasedTokenChunker,
    tokenizer: HuggingFaceTokenizer,
) -> list[PreparedChunk]:
    heading = _heading_prefix(section.headings)
    if heading and tokenizer.count_tokens(heading) >= chunker.max_tokens:
        raise ValueError(
            "The heading context alone reaches the prose chunk token budget"
        )
    section_chunker = LineBasedTokenChunker(
        tokenizer=chunker.tokenizer,
        max_tokens_override=chunker.max_tokens,
        prefix=heading,
        omit_prefix_on_overflow=False,
        serializer_provider=ChunkingSerializerProvider(),
    )
    lines = section.markdown.strip().splitlines(keepends=True)
    return [
        PreparedChunk(
            markdown=chunk,
            token_count=tokenizer.count_tokens(chunk),
            filename=section.filename,
            page_number=section.page_number,
            sheet_name=section.sheet_name,
        )
        for chunk in section_chunker.chunk_text(lines)
    ]


def _prose_document(section: ProseSection) -> DoclingDocument:
    document = DoclingDocument(name=section.filename)
    for level, heading in enumerate(section.headings, start=1):
        _ = document.add_heading(text=heading, level=level)
    _ = document.add_text(label=DocItemLabel.TEXT, text=section.markdown.strip())
    return document


def _complete_headers(section: TableSection) -> tuple[str, ...]:
    width = max(
        (len(row) for row in section.table_rows), default=len(section.table_headers)
    )
    return tuple(
        section.table_headers[index]
        if index < len(section.table_headers) and section.table_headers[index]
        else f"Column {index + 1}"
        for index in range(width)
    )


def _format_table_row(
    heading: str, headers: tuple[str, ...], row: tuple[str, ...]
) -> str:
    cells = tuple(
        row[index] if index < len(row) else "" for index in range(len(headers))
    )
    table = "| " + " | ".join(_cell(value) for value in headers) + " |\n"
    table += "| " + " | ".join("---" for _ in headers) + " |\n"
    table += "| " + " | ".join(_cell(value) for value in cells) + " |"
    return f"{heading}{table}" if heading else table


def _heading_prefix(headings: tuple[str, ...]) -> str:
    return "\n".join(
        f"{'#' * min(index + 1, 6)} {heading}" for index, heading in enumerate(headings)
    ) + ("\n\n" if headings else "")


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


@lru_cache(maxsize=1)
def _pretrained_tokenizer() -> PreTrainedTokenizerBase:
    tokenizer = AutoTokenizer.from_pretrained("sentence-transformers/all-MiniLM-L6-v2")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    # This tokenizer only counts tokens; Docling chunkers enforce max_tokens.
    # Avoid transformers' model-input length warning for intentionally whole rows.
    tokenizer.model_max_length = 1_000_000_000
    return cast(PreTrainedTokenizerBase, tokenizer)
