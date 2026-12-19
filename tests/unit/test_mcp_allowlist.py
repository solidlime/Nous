"""mcp_allowlist: Host/Origin 照合パターンの単体テスト（kanban #326）."""

from __future__ import annotations

import pytest
from starlette.requests import Request

from nous.config.mcp_allowlist import (
    host_allowed,
    host_matches,
    origin_allowed,
    origin_matches,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("pattern", "host", "expected"),
    [
        # 完全一致
        ("nous:26262", "nous:26262", True),
        ("nous", "nous", True),
        ("nous:26262", "nous:26263", False),
        ("nous", "nous:26262", False),
        # host:*
        ("nous:*", "nous:26262", True),
        ("nous:*", "nous", True),
        ("nous:*", "nous2:26262", False),
        ("NOUS:*", "Nous:26262", True),
        ("  nous:*  ", " nous:26262 ", True),
        # *
        ("*", "anything:1234", True),
        # label wildcard
        ("*.example.com:*", "a.example.com:8080", True),
        ("*.example.com:*", "a.example.com", True),
        ("*.example.com:*", "a.b.example.com:8080", False),
        ("*.example.com:*", "example.com:8080", False),
        ("*.example.com:*", ".example.com:1", False),
        # IPv4 octet wildcard
        ("192.168.50.*:*", "192.168.50.16:26262", True),
        ("192.168.50.*:*", "192.168.51.16:26262", False),
        ("192.168.50.*:*", "192.168.50.:1", False),
        ("192.168.50.*:*", "192.168.50.999:1", False),
        ("192.168.50.*:*", "192.168.50.foo:1", False),
        # *:* は全許可（ポート無しも）
        ("*:*", "anything.example:1", True),
        ("*:*", "anything", True),
        # CIDR
        ("192.168.50.0/24:*", "192.168.50.16:26262", True),
        ("192.168.50.0/24:*", "192.168.50.16", True),
        ("192.168.50.0/24:*", "192.168.51.16:26262", False),
        # IPv6
        ("[::1]:*", "[::1]:26262", True),
        ("[::1]:*", "[::1]", True),
        ("[::1]:*", "[::2]:26262", False),
        ("[::1]:*", "[::1]evil:26262", False),
        ("fd00::/8:*", "[fd00::1]:26262", True),
        ("fd00::/8:*", "[fe80::1]:26262", False),
        ("fd00::/8:*", "[fd00::1]evil:26262", False),
        # 不正・空は例外を投げず False
        ("", "nous", False),
        ("nous", "", False),
        ("192.168.50.0/99:*", "192.168.50.16:26262", False),
        ("192.168.50.0/24:*", "not-an-ip:26262", False),
        ("fd00::/8:*", "192.168.50.16:26262", False),
    ],
)
def test_host_matches(pattern: str, host: str, expected: bool) -> None:
    assert host_matches(pattern, host) is expected


@pytest.mark.parametrize(
    ("pattern", "origin", "expected"),
    [
        ("http://nous:*", "http://nous:26262", True),
        ("http://nous:*", "https://nous:26262", False),
        ("http://192.168.50.0/24:*", "http://192.168.50.16:26262", True),
        ("*://192.168.50.0/24:*", "http://192.168.50.16:26262", True),
        ("*://192.168.50.0/24:*", "https://192.168.50.16:26262", True),
        ("http://nous:26262", "http://nous:26262", True),
        ("http://localhost:*", "http://localhost", True),
        ("nous:*", "http://nous:26262", False),
        ("http://nous:*", "nous:26262", False),
        ("", "http://nous:26262", False),
    ],
)
def test_origin_matches(pattern: str, origin: str, expected: bool) -> None:
    assert origin_matches(pattern, origin) is expected


def test_allowed_helpers_scan_pattern_list() -> None:
    assert host_allowed(["nous:*", "192.168.50.0/24:*"], "192.168.50.16:26262") is True
    assert host_allowed(["nous:*"], "evil:26262") is False
    assert origin_allowed(["http://localhost:*"], "http://localhost:3000") is True
    assert origin_allowed(["http://localhost:*"], "http://evil:3000") is False


def test_transport_security_middleware_integration() -> None:
    from mcp.server.transport_security import (
        TransportSecurityMiddleware,
        TransportSecuritySettings,
    )

    import nous.main  # noqa: F401  (パッチ適用)

    mw = TransportSecurityMiddleware(
        TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["192.168.50.0/24:*"],
            allowed_origins=["http://192.168.50.0/24:*"],
        )
    )
    assert mw._validate_host("192.168.50.16:26262") is True
    assert mw._validate_host("192.168.51.16:26262") is False
    assert mw._validate_origin("http://192.168.50.16:26262") is True
    assert mw._validate_origin("http://evil.example:26262") is False
    assert mw._validate_host("nous:26262") is False


def _request(headers: list[tuple[bytes, bytes]]) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": headers,
            "query_string": b"",
            "http_version": "1.1",
            "scheme": "http",
            "server": ("test", 80),
            "client": ("test", 1),
            "root_path": "",
        }
    )


def _mw():
    from mcp.server.transport_security import (
        TransportSecurityMiddleware,
        TransportSecuritySettings,
    )

    import nous.main  # noqa: F401  (パッチ適用)

    return TransportSecurityMiddleware(
        TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["192.168.50.0/24:*", "nous:*"],
            allowed_origins=["http://192.168.50.0/24:*"],
        )
    )


async def test_validate_request_allows_configured_host() -> None:
    mw = _mw()
    req = _request([(b"host", b"192.168.50.16:26262")])
    assert await mw.validate_request(req) is None


async def test_validate_request_rejects_unlisted_host() -> None:
    mw = _mw()
    req = _request([(b"host", b"192.168.51.16:26262")])
    res = await mw.validate_request(req)
    assert res is not None
    assert res.status_code == 421


async def test_validate_request_rejects_unlisted_origin() -> None:
    mw = _mw()
    req = _request(
        [
            (b"host", b"192.168.50.16:26262"),
            (b"origin", b"http://evil.example:26262"),
        ]
    )
    res = await mw.validate_request(req)
    assert res is not None
    assert res.status_code == 403


async def test_validate_request_rejects_missing_host() -> None:
    mw = _mw()
    req = _request([])
    res = await mw.validate_request(req)
    assert res is not None
    assert res.status_code == 421


async def test_validate_request_allows_missing_origin() -> None:
    mw = _mw()
    req = _request([(b"host", b"192.168.50.16:26262")])
    assert await mw.validate_request(req) is None
