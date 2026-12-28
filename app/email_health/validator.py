"""Centralized, reusable recipient email validation service.

Single source of truth used by:
- CSV upload preview & import validation
- Manual lead additions
- Resumable existing-campaign audits
- Centralized pre-send safety gate

Honesty rules:
- NEVER claims mailbox existence solely from DNS/MX records.
- NEVER classifies CATCH_ALL or UNKNOWN as confirmed INVALID.
- Temporary DNS/network errors yield TEMPORARY_CHECK_FAILURE (never permanent INVALID).
- No aggressive SMTP mailbox probing or security bypasses.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import dns.asyncresolver
import dns.exception
import idna
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_health.config import (
    dns_cache_ttl_hours,
    max_dns_concurrency,
    temporary_retry_ttl_minutes,
    validation_ttl_hours,
)
from app.models import (
    CampaignLead,
    DiscoveredEmail,
    EmailDeliveryEvent,
    EmailDomainHealthCache,
    EmailLog,
    EmailValidationRecord,
    Lead,
    LeadReply,
)
from app.time import utcnow

log = logging.getLogger("quickly.email_health.validator")

# Canonical validation statuses (all 15 required statuses)
VALID_SYNTAX = "VALID_SYNTAX"
DOMAIN_VALID = "DOMAIN_VALID"
MX_VALID = "MX_VALID"
PUBLISHED = "PUBLISHED"
VERIFIED_WITH_EVIDENCE = "VERIFIED_WITH_EVIDENCE"
CATCH_ALL = "CATCH_ALL"
ROLE_BASED = "ROLE_BASED"
DISPOSABLE = "DISPOSABLE"
INVALID = "INVALID"
HARD_BOUNCED = "HARD_BOUNCED"
SOFT_BOUNCED = "SOFT_BOUNCED"
SUPPRESSED = "SUPPRESSED"
UNSUBSCRIBED = "UNSUBSCRIBED"
UNKNOWN = "UNKNOWN"
TEMPORARY_CHECK_FAILURE = "TEMPORARY_CHECK_FAILURE"

ALL_STATUSES = (
    VALID_SYNTAX,
    DOMAIN_VALID,
    MX_VALID,
    PUBLISHED,
    VERIFIED_WITH_EVIDENCE,
    CATCH_ALL,
    ROLE_BASED,
    DISPOSABLE,
    INVALID,
    HARD_BOUNCED,
    SOFT_BOUNCED,
    SUPPRESSED,
    UNSUBSCRIBED,
    UNKNOWN,
    TEMPORARY_CHECK_FAILURE,
)

# Send eligibility buckets
ELIGIBILITY_ELIGIBLE = "eligible"
ELIGIBILITY_RISKY = "risky"
ELIGIBILITY_BLOCKED = "blocked"
ELIGIBILITY_UNKNOWN = "unknown"

BLOCKED_STATUSES = frozenset({INVALID, HARD_BOUNCED, SUPPRESSED, UNSUBSCRIBED, DISPOSABLE})
RISKY_STATUSES = frozenset({CATCH_ALL, ROLE_BASED, SOFT_BOUNCED})
ELIGIBLE_STATUSES = frozenset({MX_VALID, PUBLISHED, VERIFIED_WITH_EVIDENCE, DOMAIN_VALID, VALID_SYNTAX})

EMAIL_MAX_LEN = 255
_LOCAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$")
_DOMAIN_ASCII_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

DISPOSABLE_DOMAINS = frozenset(
    {
        "mailinator.com",
        "guerrillamail.com",
        "guerrillamail.info",
        "guerrillamail.net",
        "guerrillamail.org",
        "10minutemail.com",
        "10minutemail.net",
        "tempmail.com",
        "temp-mail.org",
        "throwawaymail.com",
        "throwaway.email",
        "yopmail.com",
        "yopmail.fr",
        "trashmail.com",
        "getnada.com",
        "nada.email",
        "sharklasers.com",
        "dispostable.com",
        "maildrop.cc",
        "fakeinbox.com",
        "mailnesia.com",
        "mintemail.com",
        "mohmal.com",
        "mytemp.email",
        "tempail.com",
        "burnermail.io",
    }
)

ROLE_LOCAL_PARTS = frozenset(
    {
        "info",
        "hello",
        "hi",
        "contact",
        "sales",
        "support",
        "help",
        "admin",
        "administrator",
        "office",
        "team",
        "careers",
        "jobs",
        "hr",
        "billing",
        "accounts",
        "accounting",
        "finance",
        "press",
        "media",
        "marketing",
        "enquiries",
        "inquiries",
        "noreply",
        "no-reply",
        "donotreply",
        "do-not-reply",
        "postmaster",
        "abuse",
        "webmaster",
        "hostmaster",
        "security",
        "privacy",
        "legal",
        "compliance",
        "service",
        "services",
        "reception",
        "general",
    }
)

# Common typo / obviously broken TLDs caught before DNS
_BAD_TLDS = frozenset({"invalid", "local", "localhost", "test", "example"})


@dataclass
class DomainCheckResult:
    domain: str
    domain_exists: Optional[bool]
    mx_valid: Optional[bool]
    has_null_mx: bool = False
    mx_records: list[str] = field(default_factory=list)
    is_temporary_error: bool = False
    error: str = ""
    source: str = "dns"


@dataclass
class RecipientValidationResult:
    email: str
    domain: str
    status: str
    send_eligibility: str
    confidence: str
    evidence_source: str
    failure_reason: str = ""
    syntax_valid: bool = False
    domain_exists: Optional[bool] = None
    mx_valid: Optional[bool] = None
    has_null_mx: bool = False
    mx_records: list[str] = field(default_factory=list)
    is_disposable: bool = False
    is_role_based: bool = False
    is_catch_all: bool = False
    is_published_evidence: bool = False
    is_suppressed: bool = False
    is_unsubscribed: bool = False
    is_duplicate: bool = False
    historical_hard_bounces: int = 0
    historical_soft_bounces: int = 0
    historical_sends: int = 0
    last_bounce_at: Optional[str] = None
    last_send_at: Optional[str] = None
    last_validated_at: str = ""
    raw_details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_email_and_domain(raw_email: str) -> tuple[str, str, str, bool, str]:
    """Normalize email + IDNA-encode international domains.

    Returns ``(normalized_email, ascii_domain, local_part, syntax_ok, error)``.
    """
    raw = (raw_email or "").strip()
    if not raw:
        return "", "", "", False, "Email address is empty"
    if "\x00" in raw or "\r" in raw or "\n" in raw:
        return raw.lower(), "", "", False, "Email contains control characters"
    if len(raw) > EMAIL_MAX_LEN:
        return raw.lower()[:EMAIL_MAX_LEN], "", "", False, f"Email exceeds {EMAIL_MAX_LEN} characters"
    if raw.count("@") != 1:
        return raw.lower(), "", "", False, "Email must contain exactly one '@' character"

    local, dom_raw = raw.split("@", 1)
    local = local.strip()
    dom_raw = dom_raw.strip().rstrip(".").lower()

    if not local or not _LOCAL_RE.fullmatch(local):
        return f"{local}@{dom_raw}".lower(), dom_raw, local.lower(), False, "Invalid local-part syntax"
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return f"{local}@{dom_raw}".lower(), dom_raw, local.lower(), False, "Invalid dot placement in local-part"

    # IDNA handling for internationalized domains
    try:
        ascii_domain = idna.encode(dom_raw, uts46=True).decode("ascii").lower()
    except idna.IDNAError as exc:
        return f"{local}@{dom_raw}".lower(), dom_raw, local.lower(), False, f"Invalid IDNA domain: {exc}"

    if not _DOMAIN_ASCII_RE.fullmatch(ascii_domain):
        return f"{local.lower()}@{ascii_domain}", ascii_domain, local.lower(), False, "Invalid domain format"

    tld = ascii_domain.rsplit(".", 1)[-1]
    if tld in _BAD_TLDS:
        return f"{local.lower()}@{ascii_domain}", ascii_domain, local.lower(), False, f"Reserved/non-routable TLD '.{tld}'"

    return f"{local.lower()}@{ascii_domain}", ascii_domain, local.lower(), True, ""


def is_role_based_local(local_part: str) -> bool:
    base = (local_part or "").strip().lower().split("+", 1)[0]
    return base in ROLE_LOCAL_PARTS


def is_disposable_domain(domain: str) -> bool:
    dom = (domain or "").strip().lower()
    if dom in DISPOSABLE_DOMAINS:
        return True
    parts = dom.split(".")
    if len(parts) > 2 and ".".join(parts[-2:]) in DISPOSABLE_DOMAINS:
        return True
    return False


async def check_recipient_domain_dns(
    domain: str,
    *,
    db: Optional[AsyncSession] = None,
    cache: Optional[dict[str, DomainCheckResult]] = None,
    skip_dns: bool = False,
) -> DomainCheckResult:
    """Resolve recipient domain existence, MX records, and RFC 7505 Null MX with caching."""
    dom = (domain or "").strip().lower()
    if not dom:
        return DomainCheckResult(domain="", domain_exists=False, mx_valid=False, error="Empty domain")

    if cache is not None and dom in cache:
        return cache[dom]

    if skip_dns:
        res = DomainCheckResult(
            domain=dom,
            domain_exists=None,
            mx_valid=None,
            source="dns_skipped",
            error="DNS lookup skipped",
        )
        if cache is not None:
            cache[dom] = res
        return res

    # DB-level cache check
    now = utcnow()
    if db is not None:
        cached_row = (
            await db.execute(
                select(EmailDomainHealthCache).where(
                    EmailDomainHealthCache.domain == dom,
                    EmailDomainHealthCache.domain_type == "recipient",
                )
            )
        ).scalar_one_or_none()
        if cached_row and cached_row.expires_at and cached_row.expires_at > now:
            res = DomainCheckResult(
                domain=dom,
                domain_exists=cached_row.domain_exists,
                mx_valid=cached_row.mx_valid,
                has_null_mx=bool(cached_row.has_null_mx),
                mx_records=list(cached_row.mx_records or []),
                is_temporary_error=bool(cached_row.is_temporary_error),
                error=cached_row.dns_error or "",
                source="dns_cache",
            )
            if cache is not None:
                cache[dom] = res
            return res

    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 4.0
    resolver.timeout = 2.0

    domain_exists: Optional[bool] = None
    mx_valid: Optional[bool] = None
    has_null_mx = False
    mx_records: list[str] = []
    is_temp = False
    err_msg = ""

    try:
        answers = await resolver.resolve(dom, "MX")
        domain_exists = True
        hosts: list[tuple[int, str]] = []
        for r in answers:
            ex = str(r.exchange).strip().rstrip(".").lower()
            pref = int(getattr(r, "preference", 10))
            if pref == 0 and (not ex or ex == "."):
                has_null_mx = True
            elif ex:
                hosts.append((pref, ex))
        if has_null_mx and not hosts:
            mx_valid = False
            mx_records = []
            err_msg = "Domain publishes RFC 7505 Null MX (explicitly refuses email)"
        elif not hosts:
            mx_valid = False
            err_msg = "MX record exists but lists no usable mail exchange host"
        else:
            hosts.sort(key=lambda x: x[0])
            mx_valid = True
            mx_records = [h for _, h in hosts[:6]]
    except dns.asyncresolver.NXDOMAIN:
        domain_exists = False
        mx_valid = False
        err_msg = "Domain does not exist (NXDOMAIN)"
    except dns.asyncresolver.NoAnswer:
        # Check A / AAAA implicit MX fallback per RFC 5321 Section 5.1
        try:
            a_ans = await resolver.resolve(dom, "A")
            if len(a_ans) > 0:
                domain_exists = True
                mx_valid = True
                mx_records = [dom]
                err_msg = "No explicit MX record; implicit A-record mail fallback detected"
            else:
                domain_exists = True
                mx_valid = False
                err_msg = "Domain exists but has no MX or A records"
        except dns.asyncresolver.NoAnswer:
            try:
                aaaa_ans = await resolver.resolve(dom, "AAAA")
                if len(aaaa_ans) > 0:
                    domain_exists = True
                    mx_valid = True
                    mx_records = [dom]
                    err_msg = "No explicit MX record; implicit AAAA-record mail fallback detected"
                else:
                    domain_exists = True
                    mx_valid = False
                    err_msg = "Domain exists but has no MX, A, or AAAA records"
            except Exception:
                domain_exists = True
                mx_valid = False
                err_msg = "Domain exists but has no usable MX, A, or AAAA mail records"
        except (dns.exception.Timeout, dns.asyncresolver.NoNameservers) as exc:
            is_temp = True
            domain_exists = None
            mx_valid = None
            err_msg = f"Temporary DNS error during A fallback lookup: {exc}"
        except Exception as exc:
            domain_exists = True
            mx_valid = False
            err_msg = f"Domain lacks usable mail records: {exc}"
    except (dns.exception.Timeout, dns.asyncresolver.NoNameservers, dns.asyncresolver.LifetimeTimeout) as exc:
        is_temp = True
        domain_exists = None
        mx_valid = None
        err_msg = f"Temporary DNS lookup failure: {exc}"
    except Exception as exc:
        is_temp = True
        domain_exists = None
        mx_valid = None
        err_msg = f"DNS lookup inconclusive: {exc}"

    res = DomainCheckResult(
        domain=dom,
        domain_exists=domain_exists,
        mx_valid=mx_valid,
        has_null_mx=has_null_mx,
        mx_records=mx_records,
        is_temporary_error=is_temp,
        error=err_msg,
        source="dns_live",
    )

    if cache is not None:
        cache[dom] = res

    if db is not None:
        ttl = (
            dt.timedelta(minutes=temporary_retry_ttl_minutes())
            if is_temp
            else dt.timedelta(hours=dns_cache_ttl_hours())
        )
        try:
            row = (
                await db.execute(
                    select(EmailDomainHealthCache).where(
                        EmailDomainHealthCache.domain == dom,
                        EmailDomainHealthCache.domain_type == "recipient",
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = EmailDomainHealthCache(domain=dom, domain_type="recipient")
                db.add(row)
            row.domain_exists = domain_exists
            row.mx_valid = mx_valid
            row.has_null_mx = has_null_mx
            row.mx_records = mx_records
            row.is_temporary_error = is_temp
            row.dns_error = err_msg[:1000] if err_msg else None
            row.checked_at = now
            row.expires_at = now + ttl
            await db.flush()
        except Exception as exc:
            log.debug("Failed to cache recipient DNS for %s: %s", dom, exc)

    return res


async def _load_history_for_emails(
    db: AsyncSession,
    owner_id: Optional[int],
    emails: list[str],
) -> dict[str, dict[str, Any]]:
    """Batch-load existing Lead, bounce, suppression, unsubscribe, and published evidence."""
    history: dict[str, dict[str, Any]] = {
        e: {
            "lead_ids": [],
            "lead_status": None,
            "ver_status": None,
            "ver_result": None,
            "is_unsubscribed": False,
            "is_suppressed": False,
            "hard_bounces": 0,
            "soft_bounces": 0,
            "sends": 0,
            "last_bounce_at": None,
            "last_send_at": None,
            "published_evidence": False,
        }
        for e in emails
    }
    if not emails or owner_id is None:
        return history

    # 1. Existing Lead rows
    leads = (
        await db.execute(
            select(Lead).where(
                Lead.owner_id == owner_id,
                func.lower(Lead.email).in_(emails),
            )
        )
    ).scalars().all()

    lead_id_to_email: dict[int, str] = {}
    for lead in leads:
        em = (lead.email or "").strip().lower()
        info = history.get(em)
        if not info:
            continue
        info["lead_ids"].append(lead.id)
        lead_id_to_email[lead.id] = em
        st = (lead.status or "").lower()
        info["lead_status"] = st
        if st == "unsubscribed":
            info["is_unsubscribed"] = True
        elif st == "bounced":
            info["hard_bounces"] = max(info["hard_bounces"], 1)
            info["is_suppressed"] = True
        elif st == "invalid":
            info["is_suppressed"] = True
        if lead.email_verification_status:
            info["ver_status"] = str(lead.email_verification_status).lower()
            info["ver_result"] = lead.email_verification_result

    lead_ids = list(lead_id_to_email.keys())
    if lead_ids:
        # 2. CampaignLead enrollment statuses (bounced / unsubscribed / wrong_person)
        cls_rows = (
            await db.execute(
                select(CampaignLead.lead_id, CampaignLead.enrollment_status).where(
                    CampaignLead.lead_id.in_(lead_ids),
                    CampaignLead.enrollment_status.in_(("bounced", "unsubscribed", "wrong_person")),
                )
            )
        ).all()
        for lid, enr in cls_rows:
            em = lead_id_to_email.get(lid)
            if not em:
                continue
            if enr == "unsubscribed":
                history[em]["is_unsubscribed"] = True
            elif enr == "bounced":
                history[em]["hard_bounces"] = max(history[em]["hard_bounces"], 1)
                history[em]["is_suppressed"] = True
            elif enr == "wrong_person":
                history[em]["is_suppressed"] = True

        # 3. LeadReply bounce / unsubscribe classifications
        rep_rows = (
            await db.execute(
                select(LeadReply.lead_id, LeadReply.classification, LeadReply.replied_at).where(
                    LeadReply.lead_id.in_(lead_ids),
                    LeadReply.classification.in_(("BOUNCE", "MAIL_BLOCKED", "DELIVERY_FAILURE", "UNSUBSCRIBE")),
                )
            )
        ).all()
        for lid, cls_val, rep_at in rep_rows:
            em = lead_id_to_email.get(lid)
            if not em:
                continue
            if cls_val == "UNSUBSCRIBE":
                history[em]["is_unsubscribed"] = True
            elif cls_val in ("BOUNCE", "MAIL_BLOCKED"):
                history[em]["hard_bounces"] += 1
                history[em]["is_suppressed"] = True
                if rep_at and (not history[em]["last_bounce_at"] or rep_at > history[em]["last_bounce_at"]):
                    history[em]["last_bounce_at"] = rep_at
            elif cls_val == "DELIVERY_FAILURE":
                history[em]["soft_bounces"] += 1
                if rep_at and (not history[em]["last_bounce_at"] or rep_at > history[em]["last_bounce_at"]):
                    history[em]["last_bounce_at"] = rep_at

        # 4. EmailLog send counts
        log_rows = (
            await db.execute(
                select(EmailLog.lead_id, func.count(EmailLog.id), func.max(EmailLog.sent_at))
                .where(EmailLog.lead_id.in_(lead_ids))
                .group_by(EmailLog.lead_id)
            )
        ).all()
        for lid, cnt, max_sent in log_rows:
            em = lead_id_to_email.get(lid)
            if not em:
                continue
            history[em]["sends"] += int(cnt or 0)
            if max_sent and (not history[em]["last_send_at"] or max_sent > history[em]["last_send_at"]):
                history[em]["last_send_at"] = max_sent

    # 5. Normalized EmailDeliveryEvent history (matches lead_id or recipient_email)
    ev_rows = (
        await db.execute(
            select(
                EmailDeliveryEvent.recipient_email,
                EmailDeliveryEvent.event_type,
                EmailDeliveryEvent.is_permanent,
                EmailDeliveryEvent.occurred_at,
            ).where(
                EmailDeliveryEvent.owner_id == owner_id,
                func.lower(EmailDeliveryEvent.recipient_email).in_(emails),
                EmailDeliveryEvent.event_type.in_(
                    ("hard_bounce", "soft_bounce", "permanent_failure", "mail_blocked", "unsubscribe", "complaint")
                ),
            )
        )
    ).all()
    for rec_em, ev_type, is_perm, occ_at in ev_rows:
        em = (rec_em or "").strip().lower()
        if em not in history:
            continue
        if ev_type == "unsubscribe":
            history[em]["is_unsubscribed"] = True
        elif ev_type == "complaint":
            history[em]["is_suppressed"] = True
        elif ev_type in ("hard_bounce", "permanent_failure", "mail_blocked") or is_perm:
            history[em]["hard_bounces"] += 1
            history[em]["is_suppressed"] = True
            if occ_at and (not history[em]["last_bounce_at"] or occ_at > history[em]["last_bounce_at"]):
                history[em]["last_bounce_at"] = occ_at
        elif ev_type == "soft_bounce":
            history[em]["soft_bounces"] += 1
            if occ_at and (not history[em]["last_bounce_at"] or occ_at > history[em]["last_bounce_at"]):
                history[em]["last_bounce_at"] = occ_at

    # 6. Lead Finder PUBLISHED evidence (optional, safe if table empty)
    try:
        pub_rows = (
            await db.execute(
                select(func.lower(DiscoveredEmail.email)).where(
                    DiscoveredEmail.owner_id == owner_id,
                    func.lower(DiscoveredEmail.email).in_(emails),
                    DiscoveredEmail.classification == "PUBLISHED",
                )
            )
        ).scalars().all()
        for em in pub_rows:
            if em in history:
                history[em]["published_evidence"] = True
    except Exception:
        pass

    return history


def _classify_from_signals(
    *,
    norm_email: str,
    domain: str,
    syntax_ok: bool,
    syntax_err: str,
    dns_res: Optional[DomainCheckResult],
    hist: dict[str, Any],
    is_duplicate: bool,
    now_iso: str,
) -> RecipientValidationResult:
    """Deterministic precedence rules producing one canonical status & eligibility."""
    is_role = is_role_based_local(norm_email.split("@", 1)[0]) if syntax_ok else False
    is_disp = is_disposable_domain(domain) if syntax_ok else False
    ver_st = (hist.get("ver_status") or "").lower()
    is_catch_all = ver_st == "catch_all"
    is_pub = bool(hist.get("published_evidence"))
    is_unsub = bool(hist.get("is_unsubscribed"))
    is_supp = bool(hist.get("is_suppressed"))
    hard_bounces = int(hist.get("hard_bounces") or 0)
    soft_bounces = int(hist.get("soft_bounces") or 0)
    sends = int(hist.get("sends") or 0)
    last_bounce_iso = hist["last_bounce_at"].isoformat() if hist.get("last_bounce_at") else None
    last_send_iso = hist["last_send_at"].isoformat() if hist.get("last_send_at") else None

    def _build(status: str, eligibility: str, confidence: str, source: str, reason: str = "") -> RecipientValidationResult:
        return RecipientValidationResult(
            email=norm_email,
            domain=domain,
            status=status,
            send_eligibility=eligibility,
            confidence=confidence,
            evidence_source=source,
            failure_reason=reason,
            syntax_valid=syntax_ok,
            domain_exists=dns_res.domain_exists if dns_res else None,
            mx_valid=dns_res.mx_valid if dns_res else None,
            has_null_mx=dns_res.has_null_mx if dns_res else False,
            mx_records=list(dns_res.mx_records) if dns_res else [],
            is_disposable=is_disp,
            is_role_based=is_role,
            is_catch_all=is_catch_all,
            is_published_evidence=is_pub,
            is_suppressed=is_supp,
            is_unsubscribed=is_unsub,
            is_duplicate=is_duplicate,
            historical_hard_bounces=hard_bounces,
            historical_soft_bounces=soft_bounces,
            historical_sends=sends,
            last_bounce_at=last_bounce_iso,
            last_send_at=last_send_iso,
            last_validated_at=now_iso,
            raw_details={
                "lead_status": hist.get("lead_status"),
                "provider_verification_status": ver_st or None,
                "dns_source": dns_res.source if dns_res else None,
            },
        )

    # 1. Syntax check
    if not syntax_ok:
        return _build(INVALID, ELIGIBILITY_BLOCKED, "high", "syntax_validator", syntax_err)

    # 2. Historical unsubscribe (highest compliance precedence)
    if is_unsub:
        return _build(UNSUBSCRIBED, ELIGIBILITY_BLOCKED, "high", "unsubscribe_history", "Recipient previously unsubscribed")

    # 3. Historical hard bounce
    if hard_bounces > 0:
        return _build(
            HARD_BOUNCED,
            ELIGIBILITY_BLOCKED,
            "high",
            "bounce_history",
            f"Recipient previously generated {hard_bounces} permanent/hard bounce event(s)",
        )

    # 4. Suppression / invalid lead status
    if is_supp or ver_st == "invalid":
        reason = (
            "Recipient is on suppression list or marked invalid"
            if is_supp
            else "External verification previously classified address as invalid"
        )
        return _build(SUPPRESSED if is_supp else INVALID, ELIGIBILITY_BLOCKED, "high", "suppression_history", reason)

    # 5. Disposable domain
    if is_disp:
        return _build(DISPOSABLE, ELIGIBILITY_BLOCKED, "high", "disposable_list", f"Domain '{domain}' is a known disposable email provider")

    # 6. DNS checks (never misclassify temporary DNS failures as permanent invalid!)
    if dns_res is not None:
        if dns_res.domain_exists is False or dns_res.has_null_mx or dns_res.mx_valid is False:
            return _build(
                INVALID,
                ELIGIBILITY_BLOCKED,
                "high",
                dns_res.source,
                dns_res.error or "Domain does not exist or has no usable MX records",
            )
        if dns_res.is_temporary_error:
            return _build(
                TEMPORARY_CHECK_FAILURE,
                ELIGIBILITY_UNKNOWN,
                "low",
                dns_res.source,
                dns_res.error or "Temporary DNS error; retry validation later",
            )

    # 7. Catch-all (NEVER classified as confirmed invalid!)
    if is_catch_all:
        return _build(
            CATCH_ALL,
            ELIGIBILITY_RISKY,
            "medium",
            "verification_evidence",
            "Domain accepts all addresses (catch-all); individual mailbox existence cannot be confirmed",
        )

    # 8. Soft bounce history
    if soft_bounces > 0:
        return _build(
            SOFT_BOUNCED,
            ELIGIBILITY_RISKY,
            "medium",
            "bounce_history",
            f"Recipient had {soft_bounces} temporary/soft delivery failure(s)",
        )

    # 9. Strong positive evidence: external verifier valid
    if ver_st == "valid":
        return _build(
            VERIFIED_WITH_EVIDENCE,
            ELIGIBILITY_ELIGIBLE,
            "high",
            "verification_evidence",
            "Verified with provider evidence; mailbox existence NOT inferred from MX alone",
        )

    # 10. Role-based address (warning/risky, not blocked by default)
    if is_role:
        return _build(
            ROLE_BASED,
            ELIGIBILITY_RISKY,
            "medium",
            "role_detection",
            "Role-based shared address (e.g. info@, sales@); higher bounce/complaint risk",
        )

    # 11. Published evidence from public company website (Lead Finder)
    if is_pub and (dns_res is None or dns_res.mx_valid is True):
        return _build(
            PUBLISHED,
            ELIGIBILITY_ELIGIBLE,
            "medium",
            "published_evidence",
            "Address found published on a public source with valid domain MX; individual mailbox existence not SMTP-probed",
        )

    # 12. Valid MX (note: explicitly states MX != mailbox existence)
    if dns_res is not None and dns_res.mx_valid is True:
        return _build(
            MX_VALID,
            ELIGIBILITY_ELIGIBLE,
            "medium",
            dns_res.source,
            "Domain has valid MX record(s); individual mailbox existence not confirmed",
        )

    # 13. Valid domain without live DNS check
    if dns_res is not None and dns_res.domain_exists is True:
        return _build(DOMAIN_VALID, ELIGIBILITY_UNKNOWN, "low", dns_res.source, "Domain syntax valid; MX not confirmed")

    # 14. Syntax-only (DNS skipped)
    if dns_res is not None and dns_res.source == "dns_skipped":
        return _build(VALID_SYNTAX, ELIGIBILITY_UNKNOWN, "low", "syntax_validator", "Syntax valid; DNS/MX check skipped")

    # 15. Default honest unknown
    return _build(UNKNOWN, ELIGIBILITY_UNKNOWN, "low", "insufficient_evidence", "Insufficient evidence to classify deliverability")


async def validate_emails_batch(
    raw_emails: list[str],
    *,
    db: Optional[AsyncSession] = None,
    owner_id: Optional[int] = None,
    skip_dns: bool = False,
    persist: bool = False,
    use_cached_results: bool = True,
) -> list[RecipientValidationResult]:
    """Validate a batch of recipient emails with domain caching & bounded DNS concurrency."""
    if not raw_emails:
        return []

    now = utcnow()
    now_iso = now.isoformat() + "Z"

    parsed = [normalize_email_and_domain(e) for e in raw_emails]
    seen_in_batch: set[str] = set()
    dup_flags: list[bool] = []
    valid_unique_emails: list[str] = []
    unique_domains: set[str] = set()

    for norm_email, dom, _local, syntax_ok, _err in parsed:
        is_dup = bool(norm_email and norm_email in seen_in_batch)
        dup_flags.append(is_dup)
        if norm_email:
            seen_in_batch.add(norm_email)
        if syntax_ok:
            valid_unique_emails.append(norm_email)
            unique_domains.add(dom)

    unique_email_list = list(dict.fromkeys(valid_unique_emails))

    # Load DB history & optionally skip DNS for domains that don't need live lookup
    history = await _load_history_for_emails(db, owner_id, unique_email_list) if db is not None else {}

    dns_cache: dict[str, DomainCheckResult] = {}
    if not skip_dns and unique_domains:
        sem = asyncio.Semaphore(max_dns_concurrency())

        async def _check_dom(d: str) -> None:
            async with sem:
                await check_recipient_domain_dns(d, db=db, cache=dns_cache, skip_dns=False)

        # SQLAlchemy AsyncSession is not safe for concurrent coroutines sharing one session,
        # so do DB-cache reads/writes sequentially and run live DNS lookups cleanly.
        if db is None:
            await asyncio.gather(*[_check_dom(d) for d in unique_domains])
        else:
            for d in unique_domains:
                res_d = await check_recipient_domain_dns(d, db=db, cache=dns_cache, skip_dns=False)
                if d not in dns_cache and res_d is not None:
                    dns_cache[d] = res_d
    else:
        for d in unique_domains:
            dns_cache[d] = DomainCheckResult(
                domain=d,
                domain_exists=None,
                mx_valid=None,
                source="dns_skipped",
                error="DNS lookup skipped",
            )

    results: list[RecipientValidationResult] = []
    for (norm_email, dom, _local, syntax_ok, syntax_err), is_dup in zip(parsed, dup_flags):
        hist = history.get(norm_email, {})
        dns_res = dns_cache.get(dom) if syntax_ok else None
        results.append(
            _classify_from_signals(
                norm_email=norm_email,
                domain=dom,
                syntax_ok=syntax_ok,
                syntax_err=syntax_err,
                dns_res=dns_res,
                hist=hist,
                is_duplicate=is_dup,
                now_iso=now_iso,
            )
        )

    if persist and db is not None and owner_id is not None:
        await persist_validation_results(db, owner_id, results)

    return results


async def validate_single_email(
    raw_email: str,
    *,
    db: Optional[AsyncSession] = None,
    owner_id: Optional[int] = None,
    skip_dns: bool = False,
    persist: bool = False,
) -> RecipientValidationResult:
    rows = await validate_emails_batch(
        [raw_email], db=db, owner_id=owner_id, skip_dns=skip_dns, persist=persist
    )
    return rows[0]


async def persist_validation_results(
    db: AsyncSession,
    owner_id: int,
    results: list[RecipientValidationResult],
) -> None:
    """Idempotently upsert validation outcomes into ``email_validation_record``."""
    now = utcnow()
    by_email: dict[str, RecipientValidationResult] = {}
    for r in results:
        if r.email:
            by_email[r.email] = r
    if not by_email:
        return

    existing_rows = (
        await db.execute(
            select(EmailValidationRecord).where(
                EmailValidationRecord.owner_id == owner_id,
                EmailValidationRecord.email_normalized.in_(list(by_email.keys())),
            )
        )
    ).scalars().all()
    existing_map = {row.email_normalized: row for row in existing_rows}

    for em, r in by_email.items():
        ttl = (
            dt.timedelta(minutes=temporary_retry_ttl_minutes())
            if r.status == TEMPORARY_CHECK_FAILURE
            else dt.timedelta(hours=validation_ttl_hours())
        )
        row = existing_map.get(em)
        if row is None:
            row = EmailValidationRecord(
                owner_id=owner_id,
                email_normalized=em,
                domain=(r.domain or "")[:255],
            )
            db.add(row)
        row.domain = (r.domain or "")[:255]
        row.status = r.status
        row.send_eligibility = r.send_eligibility
        row.confidence = r.confidence
        row.evidence_source = (r.evidence_source or "")[:120]
        row.failure_reason = r.failure_reason or None
        row.syntax_valid = r.syntax_valid
        row.domain_exists = r.domain_exists
        row.mx_valid = r.mx_valid
        row.has_null_mx = r.has_null_mx
        row.mx_records = list(r.mx_records or [])
        row.is_disposable = r.is_disposable
        row.is_role_based = r.is_role_based
        row.is_catch_all = r.is_catch_all
        row.is_published_evidence = r.is_published_evidence
        row.is_suppressed = r.is_suppressed
        row.is_unsubscribed = r.is_unsubscribed
        row.historical_hard_bounces = r.historical_hard_bounces
        row.historical_soft_bounces = r.historical_soft_bounces
        row.historical_sends = r.historical_sends
        row.raw_details = r.raw_details or {}
        row.last_validated_at = now
        row.expires_at = now + ttl
    await db.flush()
