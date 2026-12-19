"""MCP の Host / Origin 許可リスト照合（kanban #326）.

書式:
- `nous:*`            host 完全一致 + 任意ポート（`:*`）
- `*`                 すべて許可（`*:*` も同じ）
- `*.example.com:*`   ラベル 1 つ分のワイルドカード（`*` は 1 ラベル分・空ラベル不可。`a.example.com` に一致、`a.b.example.com` と `example.com` には不一致）
- `192.168.50.*:*`    IPv4 オクテットのワイルドカード
- `192.168.50.0/24:*` CIDR（IPv4/IPv6）
- `host:26262` / `host`  完全一致（従来どおり。`:*` が無いと任意ポートにはならない）
- Origin は `scheme://` を前置: `http://192.168.50.0/24:*`（scheme は `*` も可）

照合は前後空白 strip・小文字化して行い、空や不正なパターンは例外を投げず False。
"""

from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


def _hostname(host: str) -> str:
    """host[:port] からホスト部を取り出す（`[::1]:26262` → `[::1]`）."""
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return host
        rest = host[end + 1 :]
        if rest and not re.fullmatch(r":\d+", rest):
            return host
        return host[: end + 1]
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def host_matches(pattern: str, host: str) -> bool:
    """Host ヘッダー値がパターンに一致するか."""
    p = pattern.strip().lower()
    h = host.strip().lower()
    if not p or not h:
        return False
    if p == h or p == "*":
        return True
    if not p.endswith(":*"):
        return False
    base = p[:-2]
    if base == "*":
        return True
    hostname = _hostname(h)
    if base == hostname:
        return True
    if "*" in base:
        regex = re.escape(base).replace(r"\*", "[^.]+")
        if re.fullmatch(regex, hostname) is None:
            return False
        labels = base.split(".")
        if len(labels) == 4 and all(lb == "*" or lb.isdigit() for lb in labels):
            try:
                ipaddress.ip_address(hostname)
            except ValueError:
                return False
        return True
    if "/" in base:
        try:
            network = ipaddress.ip_network(base, strict=False)
            addr = ipaddress.ip_address(hostname.strip("[]"))
            return addr.version == network.version and addr in network
        except ValueError:
            return False
    return False


def origin_matches(pattern: str, origin: str) -> bool:
    """Origin ヘッダー値がパターンに一致するか."""
    p = pattern.strip().lower()
    o = origin.strip().lower()
    if not p or not o:
        return False
    if p == o:
        return True
    if "://" not in p or "://" not in o:
        return False
    pattern_scheme, pattern_rest = p.split("://", 1)
    origin_scheme, origin_rest = o.split("://", 1)
    if pattern_scheme != "*" and pattern_scheme != origin_scheme:
        return False
    return host_matches(pattern_rest, origin_rest)


def host_allowed(patterns: Iterable[str], host: str) -> bool:
    """いずれかのパターンに Host が一致すれば True."""
    return any(host_matches(pattern, host) for pattern in patterns)


def origin_allowed(patterns: Iterable[str], origin: str) -> bool:
    """いずれかのパターンに Origin が一致すれば True."""
    return any(origin_matches(pattern, origin) for pattern in patterns)
