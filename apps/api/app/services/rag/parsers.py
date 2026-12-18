"""Document parsers: PDF, DOCX, HTML, Markdown and plain text/code."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from pathlib import Path

from app.errors import AppError

logger = logging.getLogger(__name__)

TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".xml", ".yaml", ".yml", ".toml", ".ini",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".h", ".cpp", ".cs",
    ".rb", ".php", ".sh", ".sql", ".css", ".html", ".htm", ".rst", ".log",
}


@dataclass
class ParsedSection:
    text: str
    page: int | None = None
    section: str | None = None
    heading_path: list[str] = field(default_factory=list)


@dataclass
class ParsedDocument:
    sections: list[ParsedSection]
    parser: str
    title: str | None = None
    page_count: int | None = None
    meta: dict[str, object] = field(default_factory=dict)


def _decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _parse_pdf(data: bytes) -> ParsedDocument:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        sections: list[ParsedSection] = []
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                sections.append(ParsedSection(text=text, page=index))
        title = None
        metadata = reader.metadata
        if metadata is not None:
            raw_title = metadata.title
            title = str(raw_title) if raw_title else None
    except Exception as exc:  # noqa: BLE001 - surface a safe parsing failure
        raise AppError(422, "document_parse_failed", "The PDF could not be read.") from exc
    if not sections:
        raise AppError(422, "document_empty", "No extractable text was found in this PDF.")
    return ParsedDocument(sections=sections, parser="pypdf", title=title, page_count=len(reader.pages))


def _parse_html(data: bytes) -> ParsedDocument:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    title_tag = soup.title
    title = title_tag.get_text(" ", strip=True) if title_tag else None

    sections: list[ParsedSection] = []
    heading_path: list[str] = []
    current: list[str] = []

    def flush() -> None:
        text = "\n".join(part for part in current if part.strip())
        if text.strip():
            sections.append(
                ParsedSection(
                    text=text,
                    section=heading_path[-1] if heading_path else None,
                    heading_path=list(heading_path),
                )
            )
        current.clear()

    block_tags = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "pre", "blockquote", "tr"}

    def walk(node) -> None:  # type: ignore[no-untyped-def]
        if getattr(node, "name", None) in block_tags:
            tag = node.name
            text = node.get_text(" ", strip=True)
            if tag.startswith("h") and len(tag) == 2:
                flush()
                level = int(tag[1])
                heading_path[:] = heading_path[: level - 1] + ([text] if text else [])
            elif text:
                current.append(text)
            return  # do not descend: nested blocks belong to this one
        for child in getattr(node, "children", []):
            walk(child)

    walk(soup.body or soup)
    flush()
    if not sections:
        raise AppError(422, "document_empty", "No readable text was found in this page.")
    return ParsedDocument(sections=sections, parser="beautifulsoup", title=title or None)


def _parse_docx(data: bytes) -> ParsedDocument:
    from docx import Document as DocxDocument

    try:
        document = DocxDocument(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        raise AppError(422, "document_parse_failed", "The Word document could not be read.") from exc

    sections: list[ParsedSection] = []
    heading_path: list[str] = []
    current: list[str] = []

    def flush() -> None:
        text = "\n".join(part for part in current if part.strip())
        if text.strip():
            sections.append(
                ParsedSection(
                    text=text,
                    section=heading_path[-1] if heading_path else None,
                    heading_path=list(heading_path),
                )
            )
        current.clear()

    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        style_name = paragraph.style.name if paragraph.style else ""
        if style_name.startswith("Heading") and text:
            flush()
            try:
                level = int(style_name.split()[-1])
            except (ValueError, IndexError):
                level = 1
            heading_path[:] = heading_path[: level - 1] + [text]
        elif text:
            current.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            line = " | ".join(cell for cell in cells if cell)
            if line:
                current.append(line)
    flush()
    if not sections:
        raise AppError(422, "document_empty", "No readable text was found in this document.")
    title = None
    core = document.core_properties
    if core is not None and core.title:
        title = core.title
    return ParsedDocument(sections=sections, parser="python-docx", title=title)


def _parse_text(data: bytes, parser: str) -> ParsedDocument:
    text = _decode_text(data).strip()
    if not text:
        raise AppError(422, "document_empty", "This file contains no readable text.")
    return ParsedDocument(sections=[ParsedSection(text=text)], parser=parser)


def document_kind(filename: str, content_type: str | None = None) -> str | None:
    """Classify a document as pdf/docx/html/text, or None when unsupported."""
    suffix = Path(filename).suffix.lower()
    mime = (content_type or "").lower()
    if suffix == ".pdf" or mime == "application/pdf":
        return "pdf"
    if suffix == ".docx":
        return "docx"
    if suffix in {".html", ".htm"} or mime in {"text/html", "application/xhtml+xml"}:
        return "html"
    if suffix in TEXT_EXTENSIONS or mime.startswith("text/") or mime in {
        "application/json", "application/xml", "application/yaml", "application/x-yaml",
    }:
        return "text"
    return None


def is_supported_document(filename: str, content_type: str | None = None) -> bool:
    return document_kind(filename, content_type) is not None


def parse_document(data: bytes, filename: str, content_type: str | None = None) -> ParsedDocument:
    """Parse an uploaded document by extension, falling back to content type."""
    kind = document_kind(filename, content_type)
    if kind == "pdf":
        return _parse_pdf(data)
    if kind == "docx":
        return _parse_docx(data)
    if kind == "html":
        return _parse_html(data)
    if kind == "text":
        return _parse_text(data, "text")
    raise AppError(
        415,
        "unsupported_document_type",
        "Unsupported file type. Upload PDF, DOCX, HTML, Markdown, text, or code files.",
    )


def guess_title(parsed: ParsedDocument, filename: str, fallback_url: str | None = None) -> str:
    if parsed.title and parsed.title.strip():
        return parsed.title.strip()[:300]
    for section in parsed.sections:
        if section.heading_path:
            return section.heading_path[0][:300]
    name = Path(filename).stem.strip() if filename else ""
    if name:
        return name[:300]
    if fallback_url:
        return fallback_url[:300]
    return "Untitled document"
