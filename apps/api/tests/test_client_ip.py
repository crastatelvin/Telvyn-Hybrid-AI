"""Client IP resolution tests for proxied and direct requests."""

from __future__ import annotations

from types import SimpleNamespace

from starlette.requests import Request

from app.deps import client_ip


def _request(peer: str, headers: dict[str, str] | None = None, trusted: str | None = None) -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    settings = SimpleNamespace(
        trusted_proxy_cidrs=trusted
        or "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7,169.254.0.0/16"
    )
    app = SimpleNamespace(state=SimpleNamespace(settings=settings))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": raw_headers,
        "client": (peer, 43210),
        "server": ("testserver", 80),
        "app": app,
    }
    return Request(scope)


def test_untrusted_peer_ignores_forwarded_headers() -> None:
    request = _request("203.0.113.9", {"x-forwarded-for": "1.2.3.4", "fly-client-ip": "5.6.7.8"})
    assert client_ip(request) == "203.0.113.9"


def test_trusted_proxy_walks_xff_right_to_left() -> None:
    request = _request("127.0.0.1", {"x-forwarded-for": "1.2.3.4, 203.0.113.9, 10.0.0.5"})
    assert client_ip(request) == "203.0.113.9"


def test_trusted_proxy_prefers_fly_client_ip_over_xff() -> None:
    request = _request(
        "10.0.0.2",
        {"x-forwarded-for": "1.2.3.4, 203.0.113.9", "fly-client-ip": "198.51.100.7"},
    )
    assert client_ip(request) == "198.51.100.7"


def test_trusted_proxy_without_forwarded_headers_returns_peer() -> None:
    request = _request("127.0.0.1")
    assert client_ip(request) == "127.0.0.1"


def test_invalid_xff_entry_stops_walk() -> None:
    request = _request("127.0.0.1", {"x-forwarded-for": "1.2.3.4, not-an-ip, 10.0.0.5"})
    assert client_ip(request) == "10.0.0.5"


def test_ipv6_and_port_forms_are_normalised() -> None:
    request = _request("::1", {"x-forwarded-for": "[2001:db8::1]:443"})
    assert client_ip(request) == "2001:db8::1"
    request_v4 = _request("127.0.0.1", {"x-forwarded-for": "198.51.100.4:8080"})
    assert client_ip(request_v4) == "198.51.100.4"


def test_custom_trusted_proxy_setting_is_respected() -> None:
    request = _request(
        "192.0.2.10",
        {"x-forwarded-for": "198.51.100.50"},
        trusted="192.0.2.0/24",
    )
    assert client_ip(request) == "198.51.100.50"
    request_untrusted = _request("192.0.2.10", {"x-forwarded-for": "198.51.100.50"}, trusted="10.0.0.0/8")
    assert client_ip(request_untrusted) == "192.0.2.10"
