"""Reusable security guards ported from VEER architecture (stdlib only).

Provides:
- Strict public hostname validation (blocks IP literals, localhost, internal TLDs).
- SSRF-safe DNS resolution returning only globally routable public IPs.
- Optional HaveIBeenPwned k-anonymity password check (fail-open, flag-gated).
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import socket
import urllib.error
import urllib.request
from typing import Optional

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"
)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan", ".arpa")
_BLOCKED_EXACT = {"localhost", "ip6-localhost", "metadata.google.internal"}


def is_hibp_check_enabled() -> bool:
    raw = (os.getenv("HIBP_CHECK_ENABLED") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def validate_public_domain(raw: str) -> str:
    """Normalize and strictly validate a public domain name.

    Accepts ``example.com``, ``https://example.com/path``, or ``user@example.com``.
    Rejects IP literals, ``localhost``, internal TLDs, control characters, and malformed hosts.
    """
    if not isinstance(raw, str):
        raise ValueError("Domain must be a string.")
    s = raw.strip().lower()
    if not s or len(s) > 320:
        raise ValueError("Enter a valid domain name (e.g. example.com).")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in s):
        raise ValueError("Domain contains invalid control characters.")

    # Strip scheme / path / email local part safely
    if "@" in s and "://" not in s:
        s = s.split("@", 1)[1]
    if "://" in s:
        s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if ":" in s:
        # Reject explicit ports or IPv6 literals
        raise ValueError("Do not include a port number or IP literal.")
    s = s.rstrip(".")

    if s.startswith("www.") and len(s) > 4:
        s = s[4:]

    # Reject raw IPv4/IPv6 addresses
    try:
        ipaddress.ip_address(s)
        raise ValueError("IP addresses are not permitted — enter a domain name.")
    except ValueError as exc:
        if "IP addresses are not permitted" in str(exc):
            raise

    if s in _BLOCKED_EXACT or any(s.endswith(suf) for suf in _BLOCKED_SUFFIXES):
        raise ValueError("Private, loopback, or internal hostnames are not permitted.")

    if not _HOSTNAME_RE.match(s):
        raise ValueError("Enter a valid public domain name (e.g. acme.com).")
    return s


def is_public_ip(ip_str: str) -> bool:
    """Return True only if ``ip_str`` is globally routable (not private/loopback/link-local/etc.)."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_global
        and not addr.is_private
        and not addr.is_loopback
        and not addr.is_link_local
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_unspecified
    )


def resolve_public_ips(hostname: str, port: int = 443) -> list[str]:
    """Resolve ``hostname`` and reject if ANY resolved IP is non-public (prevents DNS rebinding SSRF)."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve domain '{hostname}'.") from exc

    ips: list[str] = []
    for info in infos:
        ip_str = info[4][0]
        if not is_public_ip(ip_str):
            raise ValueError("Resolved IP address is not publicly routable.")
        if ip_str not in ips:
            ips.append(ip_str)

    if not ips:
        raise ValueError(f"No public IP addresses found for '{hostname}'.")
    return ips


def check_pwned_password(password: str, *, timeout: float = 2.5) -> Optional[bool]:
    """Check password against HaveIBeenPwned k-anonymity range API.

    Only the first 5 hex characters of the SHA-1 hash ever leave this server.
    Returns:
    - ``None`` if disabled (default) or if the API is unreachable (fail-open).
    - ``True`` if the password appears in known breaches.
    - ``False`` if not found.
    """
    if not is_hibp_check_enabled() or not password:
        return None
    sha1 = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    req = urllib.request.Request(
        f"https://api.pwnedpasswords.com/range/{prefix}",
        headers={"User-Agent": "sellGym-SecurityCheck/1.0", "Add-Padding": "true"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            body = resp.read(256_000).decode("utf-8", errors="ignore")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None

    for line in body.splitlines():
        if ":" not in line:
            continue
        h_part, count_part = line.split(":", 1)
        if h_part.strip().upper() == suffix:
            try:
                return int(count_part.strip()) > 0
            except ValueError:
                return True
    return False
