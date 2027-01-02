"""Public Domain & Email Health Teaser Scanner + Embeddable SVG Badge.

Ported cleanly from Visoora CyberS (VEER) into sellGym's Python/FastAPI stack
with zero new dependencies and zero paid APIs.

Honesty rules:
- DKIM returns UNKNOWN (never FAIL) when no common selector matches.
- DNS timeouts return UNKNOWN (never PASS or FAIL).
- Never promises 100% inbox delivery or complete security.
- Strict SSRF guard pins probes to validated globally routable IP addresses.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import html as _html
import http.client
import os
import socket
import ssl
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.email_health.domain_diagnostics import check_sender_domain_diagnostics
from app.rate_limit import limiter
from app.security_guards import resolve_public_ips, validate_public_domain
from app.time import utcnow

router = APIRouter(prefix="/api/public", tags=["public-domain-check"])

_PROBE_TIMEOUT_S = 3.5


class DomainCheckRequest(BaseModel):
    domain: str = Field(..., min_length=3, max_length=255)


def _probe_tls_and_headers_sync(domain: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run an SSRF-safe TLS cert + HTTP security headers check using IP pinning."""
    tls_info: dict[str, Any] = {
        "status": "UNKNOWN",
        "supported": False,
        "protocol": None,
        "issuer": None,
        "days_remaining": None,
        "expired": None,
        "reason": None,
    }
    headers_info: dict[str, Any] = {
        "status": "UNKNOWN",
        "http_status": None,
        "hsts": False,
        "csp": False,
        "x_frame_options": False,
        "x_content_type_options": False,
        "missing": [],
        "reason": None,
    }

    try:
        ips = resolve_public_ips(domain, 443)
    except ValueError as exc:
        tls_info["reason"] = str(exc)
        headers_info["reason"] = str(exc)
        return tls_info, headers_info

    pinned_ip = ips[0]
    ctx = ssl.create_default_context()
    raw_sock: Optional[socket.socket] = None
    ssl_sock: Optional[ssl.SSLSocket] = None

    try:
        family = socket.AF_INET6 if ":" in pinned_ip else socket.AF_INET
        raw_sock = socket.socket(family, socket.SOCK_STREAM)
        raw_sock.settimeout(_PROBE_TIMEOUT_S)
        raw_sock.connect((pinned_ip, 443))
        ssl_sock = ctx.wrap_socket(raw_sock, server_hostname=domain)
        raw_sock = None  # owned by ssl_sock

        cert = ssl_sock.getpeercert() or {}
        proto = ssl_sock.version()
        not_after = cert.get("notAfter")
        days_left: Optional[int] = None
        expired: Optional[bool] = None
        if not_after:
            try:
                exp_dt = dt.datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(
                    tzinfo=dt.timezone.utc
                )
                days_left = (exp_dt - dt.datetime.now(dt.timezone.utc)).days
                expired = days_left < 0
            except ValueError:
                pass

        issuer_cn = None
        for rdn in cert.get("issuer", ()):
            for k, v in rdn:
                if k == "commonName":
                    issuer_cn = v
                    break

        if expired:
            t_status = "FAIL"
            t_reason = "TLS certificate is expired."
        elif days_left is not None and days_left < 14:
            t_status = "WARNING"
            t_reason = f"TLS certificate expires in {days_left} day(s)."
        else:
            t_status = "PASS"
            t_reason = "Valid HTTPS TLS certificate."

        tls_info = {
            "status": t_status,
            "supported": True,
            "protocol": proto,
            "issuer": issuer_cn,
            "days_remaining": days_left,
            "expired": expired,
            "reason": t_reason,
        }

        # Reuse pinned TLS connection for a single safe HEAD request
        conn = http.client.HTTPSConnection(domain, port=443, timeout=_PROBE_TIMEOUT_S, context=ctx)
        conn.sock = ssl_sock
        ssl_sock = None  # owned by conn
        try:
            conn.request("HEAD", "/", headers={"Host": domain, "User-Agent": "sellGym-DomainCheck/1.0"})
            resp = conn.getresponse()
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            has_hsts = "strict-transport-security" in hdrs
            has_csp = "content-security-policy" in hdrs
            has_xfo = "x-frame-options" in hdrs or ("frame-ancestors" in hdrs.get("content-security-policy", "").lower())
            has_xcto = hdrs.get("x-content-type-options", "").strip().lower() == "nosniff"
            missing = [
                name
                for name, ok in (
                    ("Strict-Transport-Security (HSTS)", has_hsts),
                    ("Content-Security-Policy (CSP)", has_csp),
                    ("X-Frame-Options", has_xfo),
                    ("X-Content-Type-Options: nosniff", has_xcto),
                )
                if not ok
            ]
            h_status = "PASS" if not missing else ("WARNING" if len(missing) <= 2 else "WARNING")
            headers_info = {
                "status": h_status,
                "http_status": resp.status,
                "hsts": has_hsts,
                "csp": has_csp,
                "x_frame_options": has_xfo,
                "x_content_type_options": has_xcto,
                "missing": missing,
                "reason": "All 4 baseline security headers present." if not missing else f"{len(missing)} baseline header(s) missing.",
            }
        finally:
            conn.close()
    except ssl.SSLCertVerificationError as exc:
        tls_info = {
            **tls_info,
            "status": "FAIL",
            "reason": f"TLS certificate verification failed: {str(exc)[:140]}",
        }
        headers_info["reason"] = "Skipped because TLS verification failed."
    except (socket.timeout, TimeoutError):
        tls_info["reason"] = "HTTPS connection timed out."
        headers_info["reason"] = "HTTPS connection timed out."
    except OSError as exc:
        tls_info["reason"] = f"Could not reach HTTPS port 443: {str(exc)[:120]}"
        headers_info["reason"] = "HTTPS endpoint unreachable."
    finally:
        if ssl_sock is not None:
            try:
                ssl_sock.close()
            except OSError:
                pass
        if raw_sock is not None:
            try:
                raw_sock.close()
            except OSError:
                pass

    return tls_info, headers_info


def compute_domain_readiness(
    dns_diag: dict[str, Any],
    tls_info: dict[str, Any],
    headers_info: dict[str, Any],
) -> dict[str, Any]:
    """Compute a deterministic, explainable readiness score, grade, fixes & Founder Brief."""
    score = 100
    items: list[dict[str, Any]] = []
    fixes: list[dict[str, str]] = []

    domain = dns_diag.get("domain") or ""
    mx_valid = dns_diag.get("mx_valid")
    spf_status = dns_diag.get("spf_status") or "UNKNOWN"
    dkim_status = dns_diag.get("dkim_status") or "UNKNOWN"
    dmarc_status = dns_diag.get("dmarc_status") or "UNKNOWN"

    # MX (20 pts)
    if mx_valid is True:
        items.append({"name": "MX Mail Routing", "status": "PASS", "points": 20, "max": 20, "reason": "Active MX record(s) found."})
    elif mx_valid is False:
        score -= 20
        items.append({"name": "MX Mail Routing", "status": "FAIL", "points": 0, "max": 20, "reason": "No MX records detected — replies may bounce."})
        fixes.append({
            "area": "MX",
            "title": "Configure MX records",
            "snippet": f"{domain}.  MX  1 aspmx.l.google.com.",
        })
    else:
        items.append({"name": "MX Mail Routing", "status": "UNKNOWN", "points": 0, "max": 20, "reason": "Temporary DNS timeout while checking MX."})

    # SPF (25 pts)
    if spf_status == "PASS":
        items.append({"name": "SPF Record", "status": "PASS", "points": 25, "max": 25, "reason": "Valid single SPF record ending in ~all or -all."})
    elif spf_status == "WARNING":
        score -= 12
        items.append({"name": "SPF Record", "status": "WARNING", "points": 13, "max": 25, "reason": "SPF record exists but needs tightening or consolidation."})
        fixes.append({
            "area": "SPF",
            "title": "Keep one clean SPF TXT record",
            "snippet": f'@  TXT  "v=spf1 include:_spf.google.com ~all"',
        })
    elif spf_status == "MISSING":
        score -= 25
        items.append({"name": "SPF Record", "status": "FAIL", "points": 0, "max": 25, "reason": "Missing SPF record — spoofing risk and higher bounce likelihood."})
        fixes.append({
            "area": "SPF",
            "title": "Add an SPF TXT record",
            "snippet": f'@  TXT  "v=spf1 include:_spf.google.com ~all"',
        })
    else:
        items.append({"name": "SPF Record", "status": "UNKNOWN", "points": 0, "max": 25, "reason": "DNS timeout while checking SPF."})

    # DMARC (25 pts)
    if dmarc_status == "PASS":
        items.append({"name": "DMARC Policy", "status": "PASS", "points": 25, "max": 25, "reason": "DMARC policy is enforcing (quarantine/reject)."})
    elif dmarc_status == "WARNING":
        score -= 10
        items.append({"name": "DMARC Policy", "status": "WARNING", "points": 15, "max": 25, "reason": "DMARC record is monitoring-only (p=none)."})
        fixes.append({
            "area": "DMARC",
            "title": "Upgrade DMARC when SPF/DKIM are aligned",
            "snippet": f'_dmarc.{domain}  TXT  "v=DMARC1; p=quarantine; rua=mailto:dmarc@{domain}"',
        })
    elif dmarc_status == "MISSING":
        score -= 25
        items.append({"name": "DMARC Policy", "status": "FAIL", "points": 0, "max": 25, "reason": "Missing DMARC TXT record at _dmarc."})
        fixes.append({
            "area": "DMARC",
            "title": "Publish a starter DMARC record",
            "snippet": f'_dmarc.{domain}  TXT  "v=DMARC1; p=none; rua=mailto:dmarc@{domain}"',
        })
    else:
        items.append({"name": "DMARC Policy", "status": "UNKNOWN", "points": 0, "max": 25, "reason": "DNS timeout while checking DMARC."})

    # DKIM (informational if UNKNOWN — never penalizes custom selectors as FAIL!)
    if dkim_status == "PASS":
        items.append({"name": "DKIM Selector", "status": "PASS", "points": 10, "max": 10, "reason": f"Found selector '{dns_diag.get('dkim_selector')}'."})
    else:
        items.append({"name": "DKIM Selector", "status": "UNKNOWN", "points": 0, "max": 10, "reason": "Not found on common selectors — check custom selector inside your email provider."})

    # TLS (15 pts)
    if tls_info["status"] == "PASS":
        items.append({"name": "HTTPS / TLS Certificate", "status": "PASS", "points": 15, "max": 15, "reason": tls_info["reason"]})
    elif tls_info["status"] == "WARNING":
        score -= 8
        items.append({"name": "HTTPS / TLS Certificate", "status": "WARNING", "points": 7, "max": 15, "reason": tls_info["reason"]})
    elif tls_info["status"] == "FAIL":
        score -= 15
        items.append({"name": "HTTPS / TLS Certificate", "status": "FAIL", "points": 0, "max": 15, "reason": tls_info["reason"]})
    else:
        items.append({"name": "HTTPS / TLS Certificate", "status": "UNKNOWN", "points": 0, "max": 15, "reason": tls_info["reason"] or "HTTPS probe inconclusive."})

    # Baseline Security Headers (15 pts)
    missing_hdrs = headers_info.get("missing") or []
    if headers_info["status"] == "PASS":
        items.append({"name": "Security Headers", "status": "PASS", "points": 15, "max": 15, "reason": headers_info["reason"]})
    elif headers_info["status"] == "WARNING":
        penalty = min(15, len(missing_hdrs) * 4)
        score -= penalty
        items.append({"name": "Security Headers", "status": "WARNING", "points": max(0, 15 - penalty), "max": 15, "reason": f"Missing: {', '.join(missing_hdrs)}"})
        fixes.append({
            "area": "Headers",
            "title": "Add baseline HTTP response headers",
            "snippet": "Strict-Transport-Security: max-age=31536000; includeSubDomains\nX-Content-Type-Options: nosniff\nX-Frame-Options: DENY",
        })
    else:
        items.append({"name": "Security Headers", "status": "UNKNOWN", "points": 0, "max": 15, "reason": headers_info["reason"] or "Headers not checked."})

    score = max(0, min(100, score))
    if score >= 90:
        grade = "A+"
    elif score >= 80:
        grade = "A"
    elif score >= 70:
        grade = "B"
    elif score >= 55:
        grade = "C"
    elif score >= 40:
        grade = "D"
    else:
        grade = "F"

    passed = [i["name"] for i in items if i["status"] == "PASS"]
    failed = [i["name"] for i in items if i["status"] == "FAIL"]
    warned = [i["name"] for i in items if i["status"] == "WARNING"]

    good_news = (
        f"Passing checks: {', '.join(passed)}."
        if passed
        else "No checks passed yet — review the fixes below before sending campaigns."
    )
    attention = (
        f"Fix first: {', '.join(failed + warned)}."
        if (failed or warned)
        else "No critical DNS or TLS gaps detected in this public snapshot."
    )
    next_step = (
        fixes[0]["title"] + " and re-run this check after DNS propagates."
        if fixes
        else "Run pre-flight checks inside sellGym before launching your next campaign."
    )

    return {
        "score": score,
        "grade": grade,
        "breakdown": items,
        "fixes": fixes,
        "founder_brief": {
            "headline": f"{domain} scored {score}/100 ({grade}) on public email & web hygiene.",
            "good_news": good_news,
            "attention_needed": attention,
            "action_for_owner": next_step,
        },
        "scope_note": (
            "Public check covers MX, SPF, DMARC, common DKIM selectors, TLS certificate, "
            "and 4 baseline HTTP headers. Unknown selectors are never marked as failed. "
            "This score does not guarantee inbox placement."
        ),
    }


def _render_badge_svg(domain: str, grade: str, score: int) -> str:
    """Render an XSS-safe, CSP-safe SVG domain-hygiene badge."""
    safe_domain = _html.escape(domain[:42], quote=True)
    safe_grade = _html.escape(grade, quote=True)
    if score >= 80:
        accent = "#16A34A"
    elif score >= 55:
        accent = "#D97706"
    else:
        accent = "#DC2626"

    label_text = f"sellGym · {safe_domain}"
    value_text = f"{safe_grade} · {score}/100"
    left_w = max(130, len(label_text) * 6 + 24)
    right_w = max(84, len(value_text) * 6 + 22)
    total_w = left_w + right_w

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="28" role="img" '
        f'aria-label="{label_text}: {value_text}">'
        f'<rect width="{total_w}" height="28" rx="6" fill="#062056"/>'
        f'<rect x="{left_w}" width="{right_w}" height="28" rx="6" fill="{accent}"/>'
        f'<rect x="{left_w}" width="6" height="28" fill="{accent}"/>'
        f'<g font-family="Arial,Helvetica,sans-serif" font-size="11" font-weight="700" fill="#FFFFFF" text-anchor="middle">'
        f'<text x="{left_w // 2}" y="18">{label_text}</text>'
        f'<text x="{left_w + right_w // 2}" y="18">{value_text}</text>'
        f'</g></svg>'
    )


@router.post("/domain-check")
@limiter.limit("15/minute")
async def public_domain_check(request: Request, payload: DomainCheckRequest):
    """Run a free, unauthenticated, SSRF-safe Email & Web Domain Health Check."""
    try:
        domain = validate_public_domain(payload.domain)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    dns_diag = await check_sender_domain_diagnostics(domain, db=None, force_refresh=True)
    tls_info, headers_info = await asyncio.to_thread(_probe_tls_and_headers_sync, domain)
    assessment = compute_domain_readiness(dns_diag, tls_info, headers_info)

    base_url = (os.getenv("PUBLIC_APP_URL") or "https://app.sellgym.in").rstrip("/")
    badge_url = f"/api/public/badge/{domain}.svg"

    return {
        "domain": domain,
        "checked_at": utcnow().isoformat() + "Z",
        **assessment,
        "dns": {
            "mx_valid": dns_diag.get("mx_valid"),
            "mx_records": dns_diag.get("mx_records") or [],
            "spf_status": dns_diag.get("spf_status"),
            "spf_record": dns_diag.get("spf_record"),
            "dkim_status": dns_diag.get("dkim_status"),
            "dkim_selector": dns_diag.get("dkim_selector"),
            "dmarc_status": dns_diag.get("dmarc_status"),
            "dmarc_record": dns_diag.get("dmarc_record"),
            "alignment_status": dns_diag.get("alignment_status"),
            "warnings": dns_diag.get("warnings") or [],
        },
        "tls": tls_info,
        "headers": headers_info,
        "badge": {
            "svg_url": badge_url,
            "embed_html": (
                f'<a href="{base_url}/domain-check?d={domain}" target="_blank" rel="noopener noreferrer">'
                f'<img src="{base_url}{badge_url}" alt="sellGym Domain Check: {domain}" /></a>'
            ),
        },
    }


@router.get("/badge/{domain}.svg", include_in_schema=False)
@limiter.limit("30/minute")
async def public_domain_badge_svg(request: Request, domain: str):
    """Return a CSP-safe SVG badge summarizing public email & web hygiene."""
    try:
        clean_domain = validate_public_domain(domain)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    dns_diag = await check_sender_domain_diagnostics(clean_domain, db=None, force_refresh=False)
    tls_info, headers_info = await asyncio.to_thread(_probe_tls_and_headers_sync, clean_domain)
    assessment = compute_domain_readiness(dns_diag, tls_info, headers_info)
    svg = _render_badge_svg(clean_domain, assessment["grade"], assessment["score"])

    return Response(
        content=svg,
        media_type="image/svg+xml; charset=utf-8",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            "Cache-Control": "public, max-age=1800, stale-while-revalidate=86400",
        },
    )
