"""SSRF-conscious URL fetching for document-by-URL ingestion.

Every hop (including redirects) is re-validated: http/https only, no embedded
credentials, and hostnames resolving to private/link-local/reserved addresses
are rejected unless the deployment explicitly allows private targets. This
mirrors the provider base-URL guard but permits query strings, which fetched
pages commonly carry. Every connection is DNS-pinned through
``app.services.egress`` and each redirect hop is re-validated, so a hostname
cannot flip from public to internal between the check and the connect.
"""

from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from app.config import Settings
from app.errors import AppError
from app.services import egress
from app.services.egress import build_client
from app.services.net import _is_blocked_ip  # noqa: PLC2701 - shared guard helper

logger = logging.getLogger(__name__)

_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata.azure.internal"}
_MAX_REDIRECTS = 3


@dataclass(frozen=True)
class FetchedUrl:
    data: bytes
    content_type: str | None
    final_url: str
    title: str | None


async def _validate_fetch_url(url: str, *, allow_private: bool) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise AppError(400, "invalid_url", "URL must use http or https.")
    if parsed.username or parsed.password:
        raise AppError(400, "invalid_url", "URL cannot contain credentials.")
    if parsed.fragment:
        parsed = parsed._replace(fragment="")
        url = parsed.geturl()
        return await _validate_fetch_url(url, allow_private=allow_private)
    host = parsed.hostname
    if not host:
        raise AppError(400, "invalid_url", "URL needs a hostname.")
    if allow_private:
        return
    if host.lower() in _BLOCKED_HOSTNAMES:
        raise AppError(400, "invalid_url", "Private and metadata addresses are not allowed.")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addresses = await egress.resolve_addresses(host, port)
    except AppError as exc:
        if exc.code == "egress_unresolvable":
            raise AppError(400, "invalid_url", "URL hostname could not be resolved.") from exc
        raise
    for address in addresses:
        if _is_blocked_ip(address) or ipaddress.ip_address(address).is_private:
            raise AppError(400, "invalid_url", "URL resolves to a private or reserved address.")


def _extract_title(data: bytes, content_type: str | None) -> str | None:
    if not content_type or "html" not in content_type:
        return None
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    return title[:300] if title else None


async def fetch_url(url: str, settings: Settings, *, max_bytes: int | None = None) -> FetchedUrl:
    if max_bytes is None:
        max_bytes = settings.max_upload_mb * 1024 * 1024
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
        await _validate_fetch_url(current, allow_private=settings.allow_private_provider_urls)
        try:
            async with build_client(
                allow_private=settings.allow_private_provider_urls,
                timeout=30.0,
                headers={"User-Agent": "Telvyn/0.1 (+document ingestion)"},
            ) as client:
                async with client.stream("GET", current) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("location")
                        if not location:
                            break
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        raise AppError(
                            502,
                            "url_fetch_failed",
                            f"The URL returned HTTP {response.status_code}.",
                            retryable=True,
                        )
                    content_type = (response.headers.get("content-type") or "").split(";")[0].strip() or None
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise AppError(413, "url_too_large", "The fetched document exceeds the upload size limit.")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    return FetchedUrl(
                        data=data,
                        content_type=content_type,
                        final_url=current,
                        title=_extract_title(data, content_type),
                    )
        except httpx.HTTPError as exc:
            raise AppError(502, "url_fetch_failed", "The URL could not be fetched.", retryable=True) from exc
    raise AppError(502, "url_fetch_failed", "The URL redirected too many times.", retryable=True)
