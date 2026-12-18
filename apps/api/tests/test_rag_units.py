from __future__ import annotations

import io
import math

import pytest
from docx import Document as DocxDocument

from app.errors import AppError
from app.services.rag.chunking import chunk_parsed
from app.services.rag.embeddings import HashEmbedder
from app.services.rag.parsers import parse_document
from app.services.rag.scanning import scan_and_redact
from app.services.rag.storage import LocalObjectStorage


def test_hash_embedder_is_deterministic_and_normalised() -> None:
    embedder = HashEmbedder(64)
    first = embedder.embed_sync(["Telvyn retrieves workspace documents"])[0]
    second = embedder.embed_sync(["Telvyn retrieves workspace documents"])[0]
    other = embedder.embed_sync(["completely unrelated cooking recipe"])[0]
    assert first == second
    assert len(first) == 64
    assert math.isclose(math.sqrt(sum(v * v for v in first)), 1.0, abs_tol=1e-9)
    assert first != other


def test_scanner_redacts_credentials_and_counts_findings() -> None:
    text = (
        "api_key = sk-proj-1234567890abcdefghij\n"
        "contact owner@example.com\n"
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n"
    )
    result = scan_and_redact(text)
    assert "sk-proj-" not in result.text
    assert "BEGIN PRIVATE KEY" not in result.text
    assert "[REDACTED:credential]" in result.text
    assert result.findings["api_key"] >= 1
    assert result.findings["email"] == 1


def test_chunking_preserves_heading_paths_and_bounds_size() -> None:
    body = "\n\n".join(f"Paragraph {i} " + ("word " * 40) for i in range(30))
    markdown = f"# Architecture\n\n{body}\n\n## Storage\n\n{body}\n"
    parsed = parse_document(markdown.encode(), "notes.md")
    chunks = chunk_parsed(parsed, max_chars=600, overlap_chars=100)
    assert chunks
    assert all(len(chunk.content) <= 600 for chunk in chunks)
    paths = {tuple(chunk.heading_path) for chunk in chunks}
    assert ("Architecture",) in paths
    assert ("Architecture", "Storage") in paths


def test_html_parser_tracks_headings() -> None:
    html = b"<html><head><title>Guide</title></head><body><h1>Setup</h1><p>Install things.</p></body></html>"
    parsed = parse_document(html, "guide.html", "text/html")
    assert parsed.title == "Guide"
    assert any(section.heading_path == ["Setup"] for section in parsed.sections)


def test_docx_parser_extracts_text() -> None:
    document = DocxDocument()
    document.add_heading("Deployment", level=1)
    document.add_paragraph("Run the migration before starting the API.")
    buffer = io.BytesIO()
    document.save(buffer)
    parsed = parse_document(buffer.getvalue(), "runbook.docx")
    joined = "\n".join(section.text for section in parsed.sections)
    assert "Run the migration" in joined
    assert any(section.heading_path == ["Deployment"] for section in parsed.sections)


def test_unsupported_type_is_rejected() -> None:
    with pytest.raises(AppError) as exc:
        parse_document(b"\x00\x01\x02", "archive.zip", "application/zip")
    assert exc.value.code == "unsupported_document_type"


async def test_local_storage_round_trip_and_key_safety(tmp_path) -> None:
    storage = LocalObjectStorage(tmp_path)
    await storage.put("org/ws/file.txt", b"hello", "text/plain")
    assert await storage.exists("org/ws/file.txt")
    assert await storage.get("org/ws/file.txt") == b"hello"
    await storage.delete("org/ws/file.txt")
    assert not await storage.exists("org/ws/file.txt")
    with pytest.raises(AppError):
        await storage.put("../escape.txt", b"nope")
