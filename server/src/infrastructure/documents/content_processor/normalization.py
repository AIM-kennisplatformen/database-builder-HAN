"""Normalize supported document bytes into source ordered sections."""

from collections.abc import Iterable
from io import BytesIO

from docling.datamodel.base_models import ConversionStatus, DocumentStream
from docling.document_converter import DocumentConverter
from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.group import GroupItem
from docling_core.types.doc.items.node import DocItem, NodeItem
from docling_core.types.doc.items.table.table import TableItem
from docling_core.types.doc.items.text import SectionHeaderItem, TitleItem
from docling_core.types.doc.labels import GroupLabel

from domain.models.documents.content_preparation import (
    DocumentSection,
    ProseSection,
    SourceFile,
    TableSection,
)

SUPPORTED_DOCUMENT_EXTENSIONS = frozenset({"xlsx", "docx", "pdf", "md", "txt"})


def normalize_source(
    source: SourceFile, converter: DocumentConverter
) -> tuple[DocumentSection, ...]:
    """Normalize bytes without losing headings, table rows, or reading order."""
    suffix = file_suffix(source.filename)
    if suffix not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise ValueError(f"Unsupported document type: {source.filename}")
    if suffix == "txt":
        return _normalize_text(source)
    content = source.content
    if suffix == "md":
        content = _decode_text(source).encode("utf-8")
    stream = DocumentStream(name=source.filename, stream=BytesIO(content))
    result = converter.convert(stream)
    if result.status in {ConversionStatus.FAILURE, ConversionStatus.SKIPPED}:
        details = "; ".join(str(error) for error in result.errors)
        message = f"Could not convert {source.filename}"
        if details:
            message += f": {details}"
        raise ValueError(message)
    if suffix == "md":
        sections = tuple(_markdown_document_sections(result.document, source.filename))
    else:
        sections = tuple(_document_sections(result.document, source.filename))
    if sections:
        return sections
    if suffix == "pdf":
        explanation = (
            "PDF has no extractable text or tables; scanned PDFs are not "
            + "supported while OCR is disabled: "
        )
        raise ValueError(f"{explanation}{source.filename}")
    raise ValueError(f"No readable text or tables found in {source.filename}")


def file_suffix(filename: str) -> str:
    return filename.rsplit(".", maxsplit=1)[-1].lower() if "." in filename else ""


def _decode_text(source: SourceFile) -> str:
    try:
        return source.content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError(f"{source.filename} must be UTF-8 encoded") from error


def _normalize_text(source: SourceFile) -> tuple[DocumentSection, ...]:
    text = _decode_text(source)
    if not text.strip():
        raise ValueError(f"No readable text found in {source.filename}")
    return (ProseSection(filename=source.filename, markdown=text.strip()),)


def _document_sections(
    document: DoclingDocument, filename: str
) -> Iterable[DocumentSection]:
    headings: dict[int, str] = {}
    for item, _ in document.iterate_items(with_groups=True):
        if isinstance(item, GroupItem):
            continue
        if isinstance(item, SectionHeaderItem):
            _update_heading(headings, item.level, item.text)
            continue
        heading_path = tuple(headings[level] for level in sorted(headings))
        section = _content_section(item, document, filename, heading_path)
        if section is not None:
            yield section


def _markdown_document_sections(
    document: DoclingDocument, filename: str
) -> Iterable[DocumentSection]:
    headings: dict[int, str] = {}
    titles: list[ProseSection] = []
    has_content = False
    for item, _ in document.iterate_items(with_groups=True):
        if isinstance(item, GroupItem):
            continue
        if isinstance(item, TitleItem):
            titles.append(ProseSection(markdown=item.text.strip(), filename=filename))
            _update_heading(headings, 1, item.text)
            continue
        if isinstance(item, SectionHeaderItem):
            _update_heading(headings, item.level + 1, item.text)
            continue
        heading_path = tuple(headings[level] for level in sorted(headings))
        section = _content_section(item, document, filename, heading_path)
        if section is not None:
            has_content = True
            yield section
    if not has_content:
        yield from titles


def _content_section(
    item: object,
    document: DoclingDocument,
    filename: str,
    headings: tuple[str, ...],
) -> DocumentSection | None:
    if isinstance(item, TableItem):
        return _table_section(item, document, filename, headings)
    if isinstance(item, DocItem):
        return _prose_section(item, document, filename, headings)
    return None


def _update_heading(headings: dict[int, str], level: int, text: str) -> None:
    for depth in tuple(headings):
        if depth >= level:
            del headings[depth]
    headings[level] = text.strip()


def _table_section(
    item: TableItem,
    document: DoclingDocument,
    filename: str,
    headings: tuple[str, ...],
) -> TableSection:
    dataframe = item.export_to_dataframe(doc=document)
    headers = tuple(str(value) for value in dataframe.columns)  # pyright: ignore[reportAny]
    rows = tuple(
        tuple("" if value is None else str(value) for value in row)  # pyright: ignore[reportAny]
        for row in dataframe.itertuples(index=False, name=None)
    )
    return TableSection(
        filename=filename,
        page_number=item.prov[0].page_no if item.prov else None,
        sheet_name=_sheet_name(item, document),
        headings=headings,
        table_headers=headers,
        table_rows=rows,
    )


def _prose_section(
    item: DocItem,
    document: DoclingDocument,
    filename: str,
    headings: tuple[str, ...],
) -> ProseSection | None:
    text = getattr(item, "text", None)
    if not isinstance(text, str) or not text.strip():
        return None
    return ProseSection(
        markdown=text.strip(),
        filename=filename,
        page_number=item.prov[0].page_no if item.prov else None,
        sheet_name=_sheet_name(item, document),
        headings=headings,
    )


def _sheet_name(item: NodeItem, document: DoclingDocument) -> str | None:
    groups = {group.self_ref: group for group in document.groups}
    reference = item.parent
    for _ in range(len(groups)):
        if reference is None:
            break
        group = groups.get(reference.cref)
        if group is None:
            break
        if group.label == GroupLabel.SHEET:
            name = group.name.removeprefix("sheet: ").strip()
            return name or None
        reference = group.parent
    return None
