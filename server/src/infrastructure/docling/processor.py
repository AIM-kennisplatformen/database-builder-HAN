"""Docling content processor implementing the domain processing port."""

from typing import override

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (
    HeadingHierarchyOptions,
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption

from domain.models.documents.content_preparation import (
    ProcessedContent,
    SourceFile,
)
from domain.ports.documents.content_processor import ContentProcessor
from infrastructure.docling.chunker import chunk_sections
from infrastructure.docling.normalization import file_suffix, normalize_source


class DoclingContentProcessor(ContentProcessor):
    """Convert sources with Docling, then chunk the normalized content.

    Docling conversion is synchronous and can block the event loop for large
    documents. The processor keeps the required async port while that limitation
    remains visible to callers.
    """

    _converter: DocumentConverter

    def __init__(self) -> None:
        self._converter = _build_document_converter()

    @override
    async def process(self, source: SourceFile, max_tokens: int) -> ProcessedContent:
        sections = normalize_source(source, self._converter)
        chunks = chunk_sections(
            sections,
            max_tokens,
            use_line_chunker=file_suffix(source.filename) == "xlsx",
        )
        return ProcessedContent(sections=sections, chunks=chunks)


def _build_document_converter() -> DocumentConverter:
    pdf_options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=True,
        table_structure_options=TableStructureOptions(mode=TableFormerMode.FAST),
        heading_hierarchy_options=HeadingHierarchyOptions(enabled=True),
    )
    return DocumentConverter(
        allowed_formats=[
            InputFormat.PDF,
            InputFormat.DOCX,
            InputFormat.XLSX,
            InputFormat.MD,
        ],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_options)},
    )
