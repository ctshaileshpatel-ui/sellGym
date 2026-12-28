"""Independent email classification, hygiene, and async DNS/MX verification."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import dns.asyncresolver
import dns.exception

EMAIL_SYNTAX_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$")

FREE_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.in",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "zoho.com",
    "yandex.com",
}

DISPOSABLE_EMAIL_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "10minutemail.com",
    "tempmail.com",
    "throwawaymail.com",
    "yopmail.com",
    "trashmail.com",
    "getnada.com",
    "sharklasers.com",
    "dispostable.com",
}

ROLE_LOCAL_PARTS = {
    "info",
    "hello",
    "hi",
    "contact",
    "sales",
    "support",
    "help",
    "admin",
    "office",
    "team",
    "careers",
    "jobs",
    "hr",
    "billing",
    "accounts",
    "press",
    "media",
    "marketing",
    "enquiries",
    "inquiries",
    "noreply",
    "no-reply",
}


@dataclass
class EmailVerificationReport:
    email: str
    domain: str
    syntax_valid: bool
    is_role_based: bool
    is_free_provider: bool
    is_disposable: bool
    mx_valid: Optional[bool]
    mx_records: list[str] = field(default_factory=list)
    classification: str = "PUBLISHED"  # PUBLISHED | INFERRED | UNCONFIRMED
    verification_status: str = "UNKNOWN"  # VERIFIED | PUBLISHED | CATCH_ALL | UNKNOWN | INVALID | INFERRED
    verification_note: str = ""


def is_role_based_email(email: str) -> bool:
    local = (email or "").split("@", 1)[0].strip().lower()
    base = local.split("+", 1)[0]
    return base in ROLE_LOCAL_PARTS


def is_free_email_domain(domain: str) -> bool:
    return (domain or "").strip().lower() in FREE_EMAIL_DOMAINS


def is_disposable_domain(domain: str) -> bool:
    return (domain or "").strip().lower() in DISPOSABLE_EMAIL_DOMAINS


async def check_domain_mx(
    domain: str,
    *,
    mx_cache: Optional[dict[str, tuple[Optional[bool], list[str], str]]] = None,
) -> tuple[Optional[bool], list[str], str]:
    """Resolve MX records via dnspython async resolver (never blocks event loop)."""
    dom = (domain or "").strip().lower()
    if not dom:
        return False, [], "Empty domain"
    if mx_cache is not None and dom in mx_cache:
        return mx_cache[dom]

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 2.0

    try:
        answers = await resolver.resolve(dom, "MX")
        hosts = sorted(
            [
                str(r.exchange).rstrip(".").lower()
                for r in answers
                if str(r.exchange).strip(".")
            ]
        )
        # RFC 7505 Null MX "." indicates domain explicitly refuses email
        if not hosts or hosts == ["."]:
            res = (False, [], "Null or empty MX record")
        else:
            res = (True, hosts[:5], f"Valid MX ({', '.join(hosts[:2])})")
    except dns.asyncresolver.NXDOMAIN:
        res = (False, [], "Domain does not exist (NXDOMAIN)")
    except dns.asyncresolver.NoAnswer:
        # Check fallback A record (some mail domains rely on implicit MX)
        try:
            a_ans = await resolver.resolve(dom, "A")
            if len(a_ans) > 0:
                res = (True, [dom], "No explicit MX record; valid A record fallback")
            else:
                res = (False, [], "No MX or A records")
        except Exception:
            res = (False, [], "No MX or A records found")
    except dns.exception.Timeout:
        res = (None, [], "DNS MX lookup timed out; domain status unconfirmed")
    except Exception as exc:
        res = (None, [], f"DNS lookup inconclusive: {exc}")

    if mx_cache is not None:
        mx_cache[dom] = res
    return res


async def verify_email_candidate(
    email: str,
    *,
    classification: str = "PUBLISHED",
    mx_cache: Optional[dict[str, tuple[Optional[bool], list[str], str]]] = None,
    skip_dns: bool = False,
) -> EmailVerificationReport:
    """Assess syntax, hygiene, DNS/MX, and honest verification status without fabricating certainty."""
    norm = (email or "").strip().lower()
    syntax_ok = bool(EMAIL_SYNTAX_RE.fullmatch(norm))
    if not syntax_ok:
        return EmailVerificationReport(
            email=norm,
            domain="",
            syntax_valid=False,
            is_role_based=False,
            is_free_provider=False,
            is_disposable=False,
            mx_valid=False,
            classification=classification,
            verification_status="INVALID",
            verification_note="Invalid email syntax",
        )

    domain = norm.split("@", 1)[1]
    role = is_role_based_email(norm)
    free_prov = is_free_email_domain(domain)
    disposable = is_disposable_domain(domain)

    if disposable:
        return EmailVerificationReport(
            email=norm,
            domain=domain,
            syntax_valid=True,
            is_role_based=role,
            is_free_provider=free_prov,
            is_disposable=True,
            mx_valid=False,
            classification=classification,
            verification_status="INVALID",
            verification_note="Disposable email domain rejected",
        )

    if skip_dns:
        mx_valid, mx_records, mx_note = (None, [], "DNS lookup skipped")
    else:
        mx_valid, mx_records, mx_note = await check_domain_mx(domain, mx_cache=mx_cache)

    # IMPORTANT honesty rule:
    # - INFERRED pattern guesses can NEVER be marked VERIFIED or PUBLISHED without SMTP/evidence proof.
    # - PUBLISHED emails on MX-valid domains are marked PUBLISHED (or UNKNOWN if DNS inconclusive; INVALID if bad MX).
    if mx_valid is False:
        status = "INVALID"
        note = mx_note
    elif classification == "INFERRED":
        status = "INFERRED"
        note = f"Pattern-inferred guess (not published); {mx_note}. SMTP mailbox existence unverified."
    elif classification == "PUBLISHED":
        status = "PUBLISHED" if mx_valid is True else "UNKNOWN"
        note = (
            f"Published directly on company source; {mx_note}."
            if mx_valid is True
            else f"Published on company source; {mx_note}."
        )
    else:
        status = "UNKNOWN"
        note = mx_note

    return EmailVerificationReport(
        email=norm,
        domain=domain,
        syntax_valid=True,
        is_role_based=role,
        is_free_provider=free_prov,
        is_disposable=disposable,
        mx_valid=mx_valid,
        mx_records=mx_records,
        classification=classification,
        verification_status=status,
        verification_note=note,
    )


def infer_email_candidates_for_person(
    first_name: str,
    last_name: str,
    domain: str,
    *,
    observed_pattern: Optional[str] = None,
) -> list[tuple[str, str]]:
    """Generate strict pattern candidates (never claiming published/verified)."""
    f = re.sub(r"[^a-z]", "", (first_name or "").lower())
    l = re.sub(r"[^a-z]", "", (last_name or "").lower())
    dom = (domain or "").strip().lower()
    if not f or not dom or not re.search(r"\.[a-z]{2,24}$", dom):
        return []

    patterns: list[tuple[str, str]] = []
    if observed_pattern == "first.last" and l:
        patterns.append((f"{f}.{l}@{dom}", "first.last"))
    elif observed_pattern == "first":
        patterns.append((f"{f}@{dom}", "first"))
    elif observed_pattern == "flast" and l:
        patterns.append((f"{f[0]}{l}@{dom}", "flast"))

    # Default transparent candidate order (at most 2 candidates to avoid spam guesswork)
    defaults = [(f"{f}@{dom}", "first")]
    if l:
        defaults.insert(0, (f"{f}.{l}@{dom}", "first.last"))
    for cand in defaults:
        if cand not in patterns:
            patterns.append(cand)
    return patterns[:2]
