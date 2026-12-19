"""Egress controls: DNS pinning for outbound HTTP(S) fetches.

A DNS rebinding attack resolves a hostname to a public IP for validation and
then to an internal IP for the actual connection. This module resolves the
host once, rejects blocked addresses, and connects to that pinned IP while
still using the original hostname for TLS SNI and certificate validation.

Used by document URL ingestion. BYOK provider base URLs are validated at
registration/creation time; a forward proxy with connection pinning is the
recommended production egress control for provider traffic.
"""

from __future__ import annotations

import asyncio
import socket
from typing import Any, Final

import httpcore
import httpx

from app.errors import AppError
from app.services.net import _is_blocked_ip  # noqa: PLC2701 - shared guard helper

_BLOCKED_HOSTNAMES: Final = {
    "localhost",
    "metadata.google.internal",
    "metadata.azure.internal",
    "metadata",
}


async def resolve_addresses(host: str, port: int) -> list[str]:
    """Resolve a host and return its unique addresses.

    Extracted as a seam so callers (and tests) can control DNS without
    patching event-loop internals.
    """
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise AppError(403, "egress_unresolvable", "The hostname could not be resolved.") from exc

    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return addresses


async def resolve_allowed_ip(
    host: str,
    port: int,
    *,
    allow_private: bool,
) -> str:
    """Resolve a host and return one allowed, pinned IPv4/IPv6 address."""
    if host.lower() in _BLOCKED_HOSTNAMES:
        raise AppError(403, "egress_blocked", "That hostname is not allowed for egress.")

    addresses = await resolve_addresses(host, port)
    allowed = [
        address
        for address in addresses
        if allow_private or not _is_blocked_ip(address)
    ]
    if not allowed:
        raise AppError(
            403,
            "egress_blocked",
            "The hostname resolves only to private or reserved addresses.",
        )
    return allowed[0]


class PinnedBackend(httpcore.AnyIOBackend):
    """httpcore backend that connects to a previously validated IP address."""

    def __init__(self, *, allow_private: bool = False) -> None:
        self.allow_private = allow_private
        self._pins: dict[tuple[str, int], str] = {}

    async def connect_tcp(  # noqa: ASY109 - parameter name is required by the httpcore backend protocol
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - name required by the httpcore protocol
        local_address: str | None = None,
        socket_options: list[tuple[int, int] | None] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        key = (host, port)
        ip = self._pins.get(key)
        if ip is None:
            ip = await resolve_allowed_ip(host, port, allow_private=self.allow_private)
            self._pins[key] = ip
        # Connect to the pinned IP; httpcore still uses `host` for TLS SNI.
        return await super().connect_tcp(
            ip,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


class _PinnedTransport(httpx.AsyncHTTPTransport):
    """httpx transport with a DNS-pinned connection pool.

    Subclassing keeps httpx's request/URL adaptation intact while replacing the
    underlying httpcore pool with one backed by PinnedBackend.
    """

    def __init__(self, *, allow_private: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        pool = self._pool
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=pool._ssl_context,
            max_connections=pool._max_connections,
            max_keepalive_connections=pool._max_keepalive_connections,
            keepalive_expiry=pool._keepalive_expiry,
            http1=pool._http1,
            http2=pool._http2,
            retries=pool._retries,
            local_address=pool._local_address,
            uds=pool._uds,
            network_backend=PinnedBackend(allow_private=allow_private),
            socket_options=pool._socket_options,
        )


def build_client(
    *,
    allow_private: bool,
    timeout: float = 30.0,
    headers: dict[str, str] | None = None,
) -> httpx.AsyncClient:
    """Build an httpx client whose connections are DNS-pinned and validated."""
    return httpx.AsyncClient(
        transport=_PinnedTransport(allow_private=allow_private),
        timeout=httpx.Timeout(timeout, connect=10.0),
        headers=headers or {},
        follow_redirects=False,
    )