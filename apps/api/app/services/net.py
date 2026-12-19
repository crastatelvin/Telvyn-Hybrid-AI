"""Outbound URL validation to reduce SSRF risk for BYOK base URLs.

This is a first line of defence. A full egress policy and DNS pinning are
Phase 5 items; do not treat this as complete network isolation.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from app.errors import AppError

_BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata.azure.internal"}


def _is_blocked_ip(value: str) -> bool:
    address = ipaddress.ip_address(value)
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


async def validate_outbound_base_url(
    url: str, *, allow_private: bool, allow_http: bool
) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise AppError(400, "invalid_base_url", "Base URL must use http or https.")
    if parsed.scheme == "http" and not allow_http:
        raise AppError(400, "invalid_base_url", "Base URL must use https.")
    if parsed.username or parsed.password:
        raise AppError(400, "invalid_base_url", "Base URL cannot contain credentials.")
    if parsed.query or parsed.fragment:
        raise AppError(400, "invalid_base_url", "Base URL cannot contain a query or fragment.")
    host = parsed.hostname
    if not host:
        raise AppError(400, "invalid_base_url", "Base URL needs a hostname.")

    if allow_private:
        return
    if host.lower() in _BLOCKED_HOSTNAMES:
        raise AppError(400, "invalid_base_url", "Private and metadata addresses are not allowed.")

    try:
        addresses = await asyncio.get_running_loop().getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise AppError(400, "invalid_base_url", "Base URL hostname could not be resolved.") from exc

    for address in addresses:
        if _is_blocked_ip(address[4][0]):
            raise AppError(
                400,
                "invalid_base_url",
                "Base URL resolves to a private or reserved address.",
            )
