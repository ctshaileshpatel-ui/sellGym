"""SSRF-safe HTTP fetching, URL/domain canonicalization, robots.txt & rate controls."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app.lead_finder.config import (
    HTML_MAX_BYTES,
    HTTP_TIMEOUT_SECONDS,
    MAX_REDIRECT_HOPS,
    USER_AGENT,
)
from app.security import resolve_and_check

log = logging.getLogger("quickly.lead_finder.security")

# Per-host minimum interval to avoid hammering target websites
_MIN_HOST_INTERVAL_SEC = 0.5
_host_last_fetch: dict[str, float] = {}
_robots_cache: dict[str, tuple[float, Optional[RobotFileParser]]] = {}
_ROBOTS_TTL_SEC = 900.0

ALLOWED_CONTENT_TYPES = (
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "application/json",
    "application/ld+json",
)


@dataclass
class SafeFetchResult:
    ok: bool
    final_url: str
    status_code: int = 0
    content_type: str = ""
    text: str = ""
    error: str = ""


def normalize_domain(raw: str | None) -> str:
    """Extract lowercase canonical root host (stripping scheme, port, path, leading www.)."""
    if not raw:
        return ""
    s = raw.strip()
    if not s:
        return ""
    if "://" not in s and "@" not in s:
        s = "https://" + s
    elif "@" in s and "://" not in s:
        s = "https://" + s.split("@", 1)[-1]
    parsed = urlparse(s)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    return host


def normalize_website_url(raw: str | None) -> str:
    """Normalize a website URL to ``https://host`` or clean http/https URL."""
    if not raw:
        return ""
    s = raw.strip()
    if not s:
        return ""
    if "://" not in s:
        s = "https://" + s
    parsed = urlparse(s)
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return ""
    netloc = host
    if parsed.port and not (
        (parsed.scheme == "http" and parsed.port == 80)
        or (parsed.scheme == "https" and parsed.port == 443)
    ):
        netloc = f"{host}:{parsed.port}"
    path = parsed.path or ""
    if path == "/":
        path = ""
    return f"{parsed.scheme.lower()}://{netloc}{path}"


def validate_public_url(url: str, *, strict_dns: bool = True, allow_test_localhost: bool = False) -> tuple[bool, str]:
    """Validate scheme + SSRF safety (private/reserved IPs & cloud metadata blocked)."""
    import ipaddress
    import socket
    from app.security import is_private_ip

    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "Only http and https URLs are allowed"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "Missing hostname"
    if allow_test_localhost and host in ("127.0.0.1", "localhost", "::1"):
        return True, host
    ok, reason = resolve_and_check(host, strict_dns=strict_dns)
    if ok:
        return True, reason

    # Handle RFC 6052 NAT64 well-known prefix (64:ff9b::/96) synthesized by IPv6-only ISP
    # networks when resolving public hostnames: allow ONLY when host is a DNS domain (not raw IP)
    # and every resolved address is either a public IP or 64:ff9b::<public_ipv4>.
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False, reason  # Raw IP literal stayed blocked
    except ValueError:
        pass

    nat64_wk = ipaddress.IPv6Network("64:ff9b::/96")
    try:
        addrs = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        checked = []
        for _fam, _typ, _pro, _can, sockaddr in addrs:
            ip_obj = ipaddress.ip_address(sockaddr[0])
            if ip_obj.version == 6 and ip_obj in nat64_wk:
                embedded_v4 = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)
                if is_private_ip(str(embedded_v4)):
                    return False, reason
                checked.append(str(embedded_v4))
            elif is_private_ip(str(ip_obj)):
                return False, reason
            else:
                checked.append(str(ip_obj))
        if checked:
            return True, checked[0]
    except Exception:
        pass
    return False, reason


async def _respect_host_rate_limit(host: str) -> None:
    now = time.monotonic()
    prev = _host_last_fetch.get(host, 0.0)
    wait = _MIN_HOST_INTERVAL_SEC - (now - prev)
    if wait > 0:
        await asyncio.sleep(wait)
    _host_last_fetch[host] = time.monotonic()


async def is_allowed_by_robots(
    client: httpx.AsyncClient,
    url: str,
    *,
    allow_test_localhost: bool = False,
) -> bool:
    """Check site robots.txt politely; fail open only if robots.txt is absent (404/network)."""
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}".lower()
    now = time.monotonic()
    cached = _robots_cache.get(origin)
    if cached and (now - cached[0]) < _ROBOTS_TTL_SEC:
        rp = cached[1]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    robots_url = f"{origin}/robots.txt"
    safe, _reason = validate_public_url(robots_url, allow_test_localhost=allow_test_localhost)
    if not safe:
        return False
    rp: Optional[RobotFileParser] = None
    try:
        resp = await client.get(
            robots_url,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
            timeout=min(5.0, HTTP_TIMEOUT_SECONDS),
        )
        if resp.status_code == 200 and len(resp.content) <= 131072:
            parser = RobotFileParser()
            parser.parse(resp.text.splitlines())
            rp = parser
    except Exception:
        rp = None
    _robots_cache[origin] = (now, rp)
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


async def safe_fetch_url(
    url: str,
    *,
    client: Optional[httpx.AsyncClient] = None,
    max_bytes: int = HTML_MAX_BYTES,
    respect_robots: bool = True,
    allow_test_localhost: bool = False,
) -> SafeFetchResult:
    """Fetch a public HTTP/HTTPS URL safely with redirect-hop SSRF re-checks and size cap."""
    current_url = (url or "").strip()
    if not current_url:
        return SafeFetchResult(ok=False, final_url="", error="Empty URL")

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT_SECONDS,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"},
        )

    try:
        for hop in range(MAX_REDIRECT_HOPS + 1):
            safe, reason = validate_public_url(
                current_url,
                strict_dns=True,
                allow_test_localhost=allow_test_localhost,
            )
            if not safe:
                return SafeFetchResult(
                    ok=False,
                    final_url=current_url,
                    error=f"SSRF check blocked target: {reason}",
                )

            parsed = urlparse(current_url)
            host = (parsed.hostname or "").lower()
            await _respect_host_rate_limit(host)

            if respect_robots:
                allowed = await is_allowed_by_robots(
                    client,
                    current_url,
                    allow_test_localhost=allow_test_localhost,
                )
                if not allowed:
                    return SafeFetchResult(
                        ok=False,
                        final_url=current_url,
                        status_code=403,
                        error="Disallowed by site robots.txt",
                    )

            async with client.stream(
                "GET",
                current_url,
                follow_redirects=False,
                timeout=HTTP_TIMEOUT_SECONDS,
            ) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("location")
                    if not loc or hop >= MAX_REDIRECT_HOPS:
                        return SafeFetchResult(
                            ok=False,
                            final_url=current_url,
                            status_code=resp.status_code,
                            error="Too many redirects or missing Location header",
                        )
                    current_url = urljoin(current_url, loc.strip())
                    continue

                ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                if ct and not any(ct.startswith(a) for a in ALLOWED_CONTENT_TYPES):
                    return SafeFetchResult(
                        ok=False,
                        final_url=current_url,
                        status_code=resp.status_code,
                        content_type=ct,
                        error=f"Unsupported content-type: {ct}",
                    )

                if resp.status_code >= 400:
                    return SafeFetchResult(
                        ok=False,
                        final_url=current_url,
                        status_code=resp.status_code,
                        content_type=ct,
                        error=f"HTTP {resp.status_code}",
                    )

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes(16384):
                    total += len(chunk)
                    if total > max_bytes:
                        chunks.append(chunk[: max(0, max_bytes - (total - len(chunk)))])
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
                encoding = resp.encoding or "utf-8"
                text = raw.decode(encoding, errors="replace")
                return SafeFetchResult(
                    ok=True,
                    final_url=str(resp.url),
                    status_code=resp.status_code,
                    content_type=ct,
                    text=text,
                )

        return SafeFetchResult(ok=False, final_url=current_url, error="Redirect loop")
    except Exception as exc:
        return SafeFetchResult(ok=False, final_url=current_url, error=str(exc))
    finally:
        if own_client and client is not None:
            await client.aclose()
