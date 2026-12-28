"""Sender-domain DNS diagnostics (SPF, DKIM, DMARC, Alignment, TLS hints).

Never reports unavailable DNS data as healthy — returns UNKNOWN with an
explicit warning instead. Zero paid APIs required.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any, Optional

import dns.asyncresolver
import dns.exception
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_health.config import dns_cache_ttl_hours, temporary_retry_ttl_minutes
from app.models import EmailDomainHealthCache
from app.time import utcnow

log = logging.getLogger("quickly.email_health.domain_diagnostics")

# Common DKIM selectors for Google Workspace, Office 365, and transactional ESPs
DEFAULT_DKIM_SELECTORS = (
    "google",
    "default",
    "selector1",
    "selector2",
    "k1",
    "s1",
    "s2",
    "mail",
    "dkim",
)

GOOGLE_POSTMASTER_GUIDE = {
    "name": "Google Postmaster Tools (Optional, Free)",
    "url": "https://postmaster.google.com/",
    "setup_summary": (
        "Add and verify your sending domain via a DNS TXT record in Google Postmaster Tools "
        "to monitor domain reputation, spam rate, and authentication compliance over time."
    ),
    "limitations": [
        "Does not provide individual Gmail mailbox health.",
        "Does not report real-time per-message delivery status.",
        "Requires sufficient daily volume to Google recipients before graphs populate.",
    ],
}


def _extract_domain_from_email(email: str) -> str:
    raw = (email or "").strip().lower()
    if "@" not in raw:
        return raw
    return raw.split("@", 1)[1].strip().rstrip(".")


async def _resolve_txt(resolver: dns.asyncresolver.Resolver, name: str) -> tuple[list[str], Optional[str], bool]:
    """Return ``(txt_records, error, is_temporary)``."""
    try:
        answers = await resolver.resolve(name, "TXT")
        records = [
            "".join(
                part.decode("utf-8", errors="replace") if isinstance(part, (bytes, bytearray)) else str(part)
                for part in r.strings
            )
            for r in answers
        ]
        return records, None, False
    except (dns.asyncresolver.NXDOMAIN, dns.asyncresolver.NoAnswer):
        return [], None, False
    except (dns.exception.Timeout, dns.asyncresolver.NoNameservers, dns.asyncresolver.LifetimeTimeout) as exc:
        return [], f"Temporary DNS error for {name}: {exc}", True
    except Exception as exc:
        return [], f"DNS error for {name}: {exc}", True


async def check_sender_domain_diagnostics(
    domain_or_email: str,
    *,
    db: Optional[AsyncSession] = None,
    force_refresh: bool = False,
    skip_dns: bool = False,
    dkim_selectors: tuple[str, ...] = DEFAULT_DKIM_SELECTORS,
) -> dict[str, Any]:
    """Run SPF, DKIM, DMARC, alignment, and MX checks for a sender domain."""
    domain = _extract_domain_from_email(domain_or_email)
    now = utcnow()

    if not domain:
        return {
            "domain": "",
            "spf_status": "UNKNOWN",
            "dkim_status": "UNKNOWN",
            "dmarc_status": "UNKNOWN",
            "alignment_status": "UNKNOWN",
            "tls_support": "UNKNOWN",
            "mx_valid": None,
            "mx_records": [],
            "warnings": ["Sender domain could not be determined."],
            "checked_at": now.isoformat() + "Z",
            "postmaster_guide": GOOGLE_POSTMASTER_GUIDE,
        }

    # Check DB cache unless force_refresh
    if db is not None and not force_refresh and not skip_dns:
        cached = (
            await db.execute(
                select(EmailDomainHealthCache).where(
                    EmailDomainHealthCache.domain == domain,
                    EmailDomainHealthCache.domain_type == "sender",
                )
            )
        ).scalar_one_or_none()
        if cached and cached.expires_at and cached.expires_at > now:
            return {
                "domain": domain,
                "spf_status": cached.spf_status,
                "spf_record": cached.spf_record,
                "dkim_status": cached.dkim_status,
                "dkim_selector": cached.dkim_selector,
                "dmarc_status": cached.dmarc_status,
                "dmarc_record": cached.dmarc_record,
                "alignment_status": cached.alignment_status,
                "tls_support": cached.tls_support,
                "mx_valid": cached.mx_valid,
                "mx_records": list(cached.mx_records or []),
                "warnings": list(cached.warnings or []),
                "dns_error": cached.dns_error,
                "checked_at": cached.checked_at.isoformat() + "Z" if cached.checked_at else None,
                "cached": True,
                "postmaster_guide": GOOGLE_POSTMASTER_GUIDE,
            }

    if skip_dns:
        return {
            "domain": domain,
            "spf_status": "UNKNOWN",
            "spf_record": None,
            "dkim_status": "UNKNOWN",
            "dkim_selector": None,
            "dmarc_status": "UNKNOWN",
            "dmarc_record": None,
            "alignment_status": "UNKNOWN",
            "tls_support": "UNKNOWN",
            "mx_valid": None,
            "mx_records": [],
            "warnings": ["DNS diagnostics were skipped."],
            "checked_at": now.isoformat() + "Z",
            "cached": False,
            "postmaster_guide": GOOGLE_POSTMASTER_GUIDE,
        }

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 2.0

    warnings: list[str] = []
    any_temp_error = False
    first_err: Optional[str] = None

    # 1. MX
    mx_valid: Optional[bool] = None
    mx_records: list[str] = []
    try:
        ans = await resolver.resolve(domain, "MX")
        hosts = sorted(
            [str(r.exchange).strip().rstrip(".").lower() for r in ans if str(r.exchange).strip(".")]
        )
        mx_valid = bool(hosts)
        mx_records = hosts[:5]
    except (dns.asyncresolver.NXDOMAIN, dns.asyncresolver.NoAnswer):
        mx_valid = False
        warnings.append(f"No MX records detected for sender domain '{domain}'.")
    except Exception as exc:
        any_temp_error = True
        first_err = str(exc)
        mx_valid = None
        warnings.append(f"Could not verify MX records for '{domain}' (temporary DNS error).")

    # 2. SPF
    spf_status = "UNKNOWN"
    spf_record: Optional[str] = None
    txt_recs, spf_err, spf_temp = await _resolve_txt(resolver, domain)
    if spf_temp:
        any_temp_error = True
        first_err = first_err or spf_err
        spf_status = "UNKNOWN"
        warnings.append(f"SPF check inconclusive for '{domain}' due to DNS timeout/error.")
    else:
        spf_matches = [r for r in txt_recs if r.lower().strip().startswith("v=spf1")]
        if len(spf_matches) == 0:
            spf_status = "MISSING"
            warnings.append(f"Sender domain '{domain}' has no detectable SPF (v=spf1) TXT record.")
        elif len(spf_matches) > 1:
            spf_status = "WARNING"
            spf_record = spf_matches[0]
            warnings.append(f"Multiple SPF records detected on '{domain}'. Combine them into one TXT record.")
        else:
            spf_record = spf_matches[0]
            if "+all" in spf_record.lower():
                spf_status = "WARNING"
                warnings.append("SPF record ends with '+all', which weakens sender authentication.")
            elif "~all" in spf_record.lower() or "-all" in spf_record.lower():
                spf_status = "PASS"
            else:
                spf_status = "WARNING"
                warnings.append("SPF record found but missing a clear policy terminator (~all or -all).")

    # 3. DKIM (probe common selectors; cannot confirm custom unknown selector without header inspection)
    dkim_status = "UNKNOWN"
    dkim_selector: Optional[str] = None
    dkim_temp_seen = False
    for sel in dkim_selectors:
        dkim_txts, dkim_err, dkim_temp = await _resolve_txt(resolver, f"{sel}._domainkey.{domain}")
        if dkim_temp:
            dkim_temp_seen = True
            first_err = first_err or dkim_err
            continue
        if any("v=dkim1" in t.lower() or "p=" in t.lower() for t in dkim_txts):
            dkim_status = "PASS"
            dkim_selector = sel
            break
    if dkim_status != "PASS":
        if dkim_temp_seen:
            any_temp_error = True
        dkim_status = "UNKNOWN"
        warnings.append(
            f"No DKIM record found on common selectors for '{domain}'. Custom selectors must be verified in your provider."
        )

    # 4. DMARC
    dmarc_status = "UNKNOWN"
    dmarc_record: Optional[str] = None
    dmarc_txts, dmarc_err, dmarc_temp = await _resolve_txt(resolver, f"_dmarc.{domain}")
    if dmarc_temp:
        any_temp_error = True
        first_err = first_err or dmarc_err
        dmarc_status = "UNKNOWN"
        warnings.append(f"DMARC check inconclusive for '{domain}' due to DNS timeout/error.")
    else:
        dm_matches = [r for r in dmarc_txts if r.lower().strip().startswith("v=dmarc1")]
        if not dm_matches:
            dmarc_status = "MISSING"
            warnings.append(f"Your sender domain '{domain}' has no detectable DMARC record (_dmarc.{domain}).")
        else:
            dmarc_record = dm_matches[0]
            pol_m = re.search(r"\bp\s*=\s*(none|quarantine|reject)", dmarc_record, re.I)
            pol = pol_m.group(1).lower() if pol_m else ""
            if pol in ("quarantine", "reject"):
                dmarc_status = "PASS"
            elif pol == "none":
                dmarc_status = "WARNING"
                warnings.append("DMARC record uses p=none (monitoring only). Consider p=quarantine/reject once aligned.")
            else:
                dmarc_status = "WARNING"
                warnings.append("DMARC record found but policy tag (p=) could not be parsed.")

    # 5. Alignment assessment (derived from SPF/DKIM/DMARC presence — never overclaimed)
    if spf_status == "PASS" and dmarc_status == "PASS" and dkim_status == "PASS":
        alignment_status = "PASS"
    elif spf_status == "PASS" and dmarc_status in ("PASS", "WARNING"):
        alignment_status = "PARTIAL"
    elif dmarc_status == "MISSING" or spf_status == "MISSING":
        alignment_status = "WARNING"
    else:
        alignment_status = "UNKNOWN"

    # TLS transport support cannot be inferred purely from TXT records (depends on MTA/Gmail API)
    tls_support = "UNKNOWN"

    # Persist cache
    if db is not None:
        ttl = (
            dt.timedelta(minutes=temporary_retry_ttl_minutes())
            if any_temp_error
            else dt.timedelta(hours=dns_cache_ttl_hours())
        )
        try:
            row = (
                await db.execute(
                    select(EmailDomainHealthCache).where(
                        EmailDomainHealthCache.domain == domain,
                        EmailDomainHealthCache.domain_type == "sender",
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = EmailDomainHealthCache(domain=domain, domain_type="sender")
                db.add(row)
            row.domain_exists = mx_valid if mx_valid is not None else None
            row.mx_valid = mx_valid
            row.mx_records = mx_records
            row.spf_status = spf_status
            row.spf_record = spf_record
            row.dkim_status = dkim_status
            row.dkim_selector = dkim_selector
            row.dmarc_status = dmarc_status
            row.dmarc_record = dmarc_record
            row.alignment_status = alignment_status
            row.tls_support = tls_support
            row.warnings = warnings
            row.dns_error = first_err[:1000] if first_err else None
            row.is_temporary_error = any_temp_error
            row.checked_at = now
            row.expires_at = now + ttl
            await db.flush()
        except Exception as exc:
            log.debug("Failed to cache sender domain diagnostics for %s: %s", domain, exc)

    return {
        "domain": domain,
        "spf_status": spf_status,
        "spf_record": spf_record,
        "dkim_status": dkim_status,
        "dkim_selector": dkim_selector,
        "dmarc_status": dmarc_status,
        "dmarc_record": dmarc_record,
        "alignment_status": alignment_status,
        "tls_support": tls_support,
        "mx_valid": mx_valid,
        "mx_records": mx_records,
        "warnings": warnings,
        "dns_error": first_err,
        "checked_at": now.isoformat() + "Z",
        "cached": False,
        "postmaster_guide": GOOGLE_POSTMASTER_GUIDE,
    }
