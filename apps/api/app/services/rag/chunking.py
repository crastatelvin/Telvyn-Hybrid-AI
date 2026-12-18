"""Structure-aware chunking with heading paths, page numbers, and overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.rag.parsers import ParsedDocument, ParsedSection

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass
class ChunkDraft:
    content: str
    heading_path: list[str] = field(default_factory=list)
    page: int | None = None
    section: str | None = None
    token_count: int = 0
    meta: dict[str, object] = field(default_factory=dict)


def approx_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text.strip() else 0


def _hard_split(text: str, max_chars: int, overlap: int) -> list[str]:
    pieces: list[str] = []
    step = max(1, max_chars - overlap)
    start = 0
    while start < len(text):
        pieces.append(text[start : start + max_chars])
        start += step
    return pieces


def _chunks_for_section(
    section: ParsedSection,
    parser: str,
    *,
    max_chars: int,
    overlap_chars: int,
) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    heading_path = list(section.heading_path)
    buffer: list[str] = []

    def emit(content: str, path: list[str]) -> None:
        cleaned = content.strip()
        if len(cleaned) < 40:
            return
        chunks.append(
            ChunkDraft(
                content=cleaned,
                heading_path=list(path),
                page=section.page,
                section=section.section or (path[-1] if path else None),
                token_count=approx_tokens(cleaned),
                meta={"chars": len(cleaned), "parser": parser},
            )
        )

    def flush() -> None:
        if buffer:
            emit("\n".join(buffer), heading_path)
            buffer.clear()

    for line in section.text.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            heading_path = heading_path[: level - 1] + [heading.group(2)]
            buffer.append(line)
            continue
        if len(line) > max_chars:
            flush()
            for piece in _hard_split(line, max_chars, overlap_chars):
                emit(piece, heading_path)
            continue
        current_len = sum(len(part) + 1 for part in buffer)
        if buffer and current_len + len(line) + 1 > max_chars:
            last = "\n".join(buffer)
            emit(last, heading_path)
            buffer.clear()
            if overlap_chars and len(last) > overlap_chars:
                buffer.append(last[-overlap_chars:].lstrip())
        buffer.append(line)
    flush()
    return chunks


def chunk_parsed(
    parsed: ParsedDocument,
    *,
    max_chars: int = 2400,
    overlap_chars: int = 200,
) -> list[ChunkDraft]:
    max_chars = max(200, max_chars)
    overlap_chars = min(max(0, overlap_chars), max_chars // 2)
    chunks: list[ChunkDraft] = []
    for section in parsed.sections:
        chunks.extend(
            _chunks_for_section(
                section,
                parsed.parser,
                max_chars=max_chars,
                overlap_chars=overlap_chars,
            )
        )
    return chunks
