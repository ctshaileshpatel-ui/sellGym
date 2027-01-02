"""Tests for VEER-ported sellGym security guards, public domain check & SVG badge."""
from __future__ import annotations

import hashlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.routers import public_domain_check as pdc_router
from app.security_guards import (
    check_pwned_password,
    is_public_ip,
    resolve_public_ips,
    validate_public_domain,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("acme.com", "acme.com"),
        ("HTTPS://www.Acme.IO/pricing?ref=1", "acme.io"),
        ("founder@example.org", "example.org"),
        ("mail.company.co.uk.", "mail.company.co.uk"),
    ],
)
def test_validate_public_domain_normalizes_valid(raw, expected):
    assert validate_public_domain(raw) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "localhost",
        "api.localhost",
        "printer.local",
        "metadata.google.internal",
        "127.0.0.1",
        "169.254.169.254",
        "10.0.0.5",
        "::1",
        "acme.com:8443",
        "bad\nheader.com",
        "<script>.com",
    ],
)
def test_validate_public_domain_rejects_unsafe(bad):
    with pytest.raises(ValueError):
        validate_public_domain(bad)


def test_ssrf_ip_guard_blocks_private_and_metadata():
    assert is_public_ip("93.184.216.34") is True
    for bad_ip in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254", "0.0.0.0", "::1"):
        assert is_public_ip(bad_ip) is False

    # DNS rebinding / private A record must fail loudly
    with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 443))]):
        with pytest.raises(ValueError, match="not publicly routable"):
            resolve_public_ips("evil.example.com")


def test_hibp_check_flag_off_and_k_anonymity(monkeypatch):
    # Off by default -> returns None without making any network request
    monkeypatch.delenv("HIBP_CHECK_ENABLED", raising=False)
    assert check_pwned_password("password123") is None

    # Enabled -> sends ONLY 5-char SHA-1 prefix
    monkeypatch.setenv("HIBP_CHECK_ENABLED", "true")
    pw = "SuperLeakedTestPassword!"
    sha1 = hashlib.sha1(pw.encode("utf-8")).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]

    fake_resp = MagicMock()
    fake_resp.status = 200
    fake_resp.read.return_value = f"{suffix}:42\nDEADBEEF:1\n".encode("utf-8")
    fake_resp.__enter__.return_value = fake_resp

    seen_urls = []

    def _fake_urlopen(req, timeout=2.5):
        seen_urls.append(req.full_url)
        return fake_resp

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        assert check_pwned_password(pw) is True
        assert seen_urls == [f"https://api.pwnedpasswords.com/range/{prefix}"]

    # Fail-open on network error
    with patch("urllib.request.urlopen", side_effect=OSError("offline")):
        assert check_pwned_password(pw) is None


@pytest.mark.asyncio
async def test_public_domain_check_and_svg_badge_honesty_and_csp():
    app = FastAPI()
    app.include_router(pdc_router.router)

    fake_dns = {
        "domain": "acme.org",
        "mx_valid": True,
        "mx_records": ["aspmx.l.google.com"],
        "spf_status": "PASS",
        "spf_record": "v=spf1 include:_spf.google.com ~all",
        "dkim_status": "UNKNOWN",
        "dkim_selector": None,
        "dmarc_status": "MISSING",
        "dmarc_record": None,
        "alignment_status": "WARNING",
        "warnings": [],
    }
    fake_tls = {
        "status": "PASS",
        "supported": True,
        "protocol": "TLSv1.3",
        "issuer": "Let's Encrypt",
        "days_remaining": 60,
        "expired": False,
        "reason": "Valid HTTPS TLS certificate.",
    }
    fake_hdrs = {
        "status": "WARNING",
        "http_status": 200,
        "hsts": True,
        "csp": False,
        "x_frame_options": True,
        "x_content_type_options": True,
        "missing": ["Content-Security-Policy (CSP)"],
        "reason": "1 baseline header(s) missing.",
    }

    with (
        patch.object(pdc_router, "check_sender_domain_diagnostics", new=AsyncMock(return_value=fake_dns)),
        patch.object(pdc_router, "_probe_tls_and_headers_sync", return_value=(fake_tls, fake_hdrs)),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # SSRF attempt rejected
            bad = await ac.post("/api/public/domain-check", json={"domain": "169.254.169.254"})
            assert bad.status_code == 400

            res = await ac.post("/api/public/domain-check", json={"domain": "https://www.acme.org/"})
            assert res.status_code == 200
            data = res.json()
            assert data["domain"] == "acme.org"
            assert data["score"] == 71  # 100 - 25 (DMARC missing) - 4 (1 missing header)
            assert data["grade"] == "B"
            # Honesty rule: unknown DKIM selector MUST remain UNKNOWN (never FAIL)
            dkim_row = next(r for r in data["breakdown"] if r["name"] == "DKIM Selector")
            assert dkim_row["status"] == "UNKNOWN"
            assert "does not guarantee inbox placement" in data["scope_note"]
            assert any(f["area"] == "DMARC" for f in data["fixes"])
            assert "/api/public/badge/acme.org.svg" in data["badge"]["svg_url"]

            # SVG badge security headers
            svg_res = await ac.get("/api/public/badge/acme.org.svg")
            assert svg_res.status_code == 200
            assert "image/svg+xml" in svg_res.headers["content-type"]
            assert svg_res.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in svg_res.headers["content-security-policy"]
            assert "acme.org" in svg_res.text

            # Malicious badge domain rejected
            bad_svg = await ac.get("/api/public/badge/127.0.0.1.svg")
            assert bad_svg.status_code == 400
