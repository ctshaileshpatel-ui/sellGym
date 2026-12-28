"""USD billing, plan entitlements, Razorpay verification, QR/PDF receipts, and renewal lifecycle."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import logging
import os
import secrets
from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import and_, delete, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.auth import FOUNDER_ADMIN_EMAIL, is_super_admin, owner_clause
from app.transactional_email import (
    SUPPORT_EMAIL,
    mask_email,
    send_smtp_html_email_sync as _shared_send_smtp_html_email_sync,
    smtp_transport_config as _smtp_transport_config,
)
from app.models import (
    BillingReminder,
    Campaign,
    CampaignLead,
    EmailLog,
    Inbox,
    Lead,
    LeadReply,
    Payment,
    PaymentReceipt,
    QueueSlot,
    TrialIdentityClaim,
    User,
)
from app.settings_manager import settings

log = logging.getLogger("quickly.billing")

SUPPORT_EMAIL = "sellgym.support@gmail.com"

PLAN_CONFIG: dict[str, dict[str, Any]] = {
    "trial": {
        "tier": "trial",
        "name": "14-Day Free Trial",
        "family": "trial",
        "interval": "trial",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 14,
        "max_inboxes": 2,
        "max_emails_limit": 500,
        "emails_period": "trial",
        "max_contacts_limit": 500,
        "paid": False,
    },
    "solo_monthly": {
        "tier": "solo_monthly",
        "name": "Solo Monthly",
        "family": "solo",
        "interval": "monthly",
        "amount_usd_cents": 2099,
        "amount_display": "$20.99",
        "duration_days": 30,
        "max_inboxes": 5,
        "max_emails_limit": 7500,
        "emails_period": "monthly",
        "max_contacts_limit": 2500,
        "paid": True,
    },
    "solo_yearly": {
        "tier": "solo_yearly",
        "name": "Solo Yearly",
        "family": "solo",
        "interval": "yearly",
        "amount_usd_cents": 20900,
        "amount_display": "$209.00",
        "duration_days": 365,
        "max_inboxes": 5,
        "max_emails_limit": 7500,
        "emails_period": "monthly",
        "max_contacts_limit": 2500,
        "paid": True,
    },
    "agency_monthly": {
        "tier": "agency_monthly",
        "name": "Agency Monthly",
        "family": "agency",
        "interval": "monthly",
        "amount_usd_cents": 4900,
        "amount_display": "$49.00",
        "duration_days": 30,
        "max_inboxes": 10,
        "max_emails_limit": 25000,
        "emails_period": "monthly",
        "max_contacts_limit": 10000,
        "paid": True,
    },
    "agency_yearly": {
        "tier": "agency_yearly",
        "name": "Agency Yearly",
        "family": "agency",
        "interval": "yearly",
        "amount_usd_cents": 49000,
        "amount_display": "$490.00",
        "duration_days": 365,
        "max_inboxes": 10,
        "max_emails_limit": 25000,
        "emails_period": "monthly",
        "max_contacts_limit": 10000,
        "paid": True,
    },
    # Legacy tiers retained strictly for existing paying customers and historical ledger/receipts
    "monthly": {
        "tier": "monthly",
        "name": "Solo Monthly (Legacy Pro)",
        "family": "solo",
        "interval": "monthly",
        "amount_usd_cents": 2099,
        "amount_display": "$20.99",
        "duration_days": 30,
        "max_inboxes": 5,
        "max_emails_limit": 7500,
        "emails_period": "monthly",
        "max_contacts_limit": 2500,
        "paid": True,
        "legacy": True,
    },
    "yearly": {
        "tier": "yearly",
        "name": "Solo Yearly (Legacy Pro)",
        "family": "solo",
        "interval": "yearly",
        "amount_usd_cents": 20990,
        "amount_display": "$209.90",
        "duration_days": 365,
        "max_inboxes": 5,
        "max_emails_limit": 7500,
        "emails_period": "monthly",
        "max_contacts_limit": 2500,
        "paid": True,
        "legacy": True,
    },
    "admin_unlimited": {
        "tier": "admin_unlimited",
        "name": "Admin — Unlimited Access",
        "family": "admin",
        "interval": "unlimited",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 36500,
        "max_inboxes": 9999,
        "max_emails_limit": 9999999,
        "emails_period": "unlimited",
        "max_contacts_limit": 9999999,
        "paid": True,
    },
    "expired": {
        "tier": "expired",
        "name": "Expired",
        "family": "expired",
        "interval": "expired",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 0,
        "max_inboxes": 0,
        "max_emails_limit": 0,
        "emails_period": "expired",
        "max_contacts_limit": 0,
        "paid": False,
    },
}

CHECKOUT_PAID_PLANS = ("solo_monthly", "solo_yearly", "agency_monthly", "agency_yearly")
PAID_PLANS = ("solo_monthly", "solo_yearly", "agency_monthly", "agency_yearly", "monthly", "yearly")
LEGACY_CHECKOUT_ALIASES: dict[str, str] = {
    "monthly": "solo_monthly",
    "yearly": "solo_yearly",
}

RAZORPAY_PLAN_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "solo_monthly": ("RAZORPAY_PLAN_SOLO_MONTHLY", "RAZORPAY_PLAN_ID_SOLO_MONTHLY"),
    "solo_yearly": ("RAZORPAY_PLAN_SOLO_YEARLY", "RAZORPAY_PLAN_ID_SOLO_YEARLY"),
    "agency_monthly": ("RAZORPAY_PLAN_AGENCY_MONTHLY", "RAZORPAY_PLAN_ID_AGENCY_MONTHLY"),
    "agency_yearly": ("RAZORPAY_PLAN_AGENCY_YEARLY", "RAZORPAY_PLAN_ID_AGENCY_YEARLY"),
}

_SEND_QUOTA_LOCKS: dict[int, asyncio.Lock] = {}


def get_send_quota_lock(user_id: int) -> asyncio.Lock:
    lock = _SEND_QUOTA_LOCKS.get(int(user_id))
    if lock is None:
        lock = asyncio.Lock()
        _SEND_QUOTA_LOCKS[int(user_id)] = lock
    return lock


def get_razorpay_plan_id(plan_tier: str) -> str:
    keys = RAZORPAY_PLAN_ENV_KEYS.get((plan_tier or "").strip().lower(), ())
    for env_key in keys:
        val = os.getenv(env_key, "").strip()
        if val:
            return val
    return ""


def get_tier_by_razorpay_plan_id(plan_id: str | None) -> str | None:
    target = (plan_id or "").strip()
    if not target:
        return None
    for tier in CHECKOUT_PAID_PLANS:
        if get_razorpay_plan_id(tier) == target:
            return tier
    return None


def canonicalize_email_for_trial(email: str) -> str:
    """Normalize email aliases (e.g., +tag and Gmail dots) for trial abuse detection."""
    cleaned = (email or "").strip().lower()
    if "@" not in cleaned:
        return cleaned
    local, domain = cleaned.rsplit("@", 1)
    if domain == "googlemail.com":
        domain = "gmail.com"
    if "+" in local:
        local = local.split("+", 1)[0]
    if domain == "gmail.com":
        local = local.replace(".", "")
    return f"{local}@{domain}"


def hash_trial_identity(value: str) -> str:
    return hashlib.sha256((value or "").strip().encode("utf-8")).hexdigest()


async def assign_initial_trial_for_new_user(
    db: AsyncSession,
    user: User,
    *,
    oauth_provider: str | None = None,
    oauth_sub: str | None = None,
    now: datetime | None = None,
) -> bool:
    """Grant a 14-day / 2-inbox / 500-send / 500-contact trial only once per unique identity."""
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        ensure_user_billing_defaults(user, ref)
        return True

    canonical_hash = hash_trial_identity(canonicalize_email_for_trial(user.email))
    sub_hash = (
        hash_trial_identity(f"{oauth_provider}:{oauth_sub}")
        if (oauth_provider and oauth_sub)
        else None
    )

    conditions = [TrialIdentityClaim.canonical_email_hash == canonical_hash]
    if sub_hash:
        conditions.append(TrialIdentityClaim.oauth_sub_hash == sub_hash)

    existing_claim = (
        await db.execute(select(TrialIdentityClaim).where(or_(*conditions)).limit(1))
    ).scalar_one_or_none()

    if existing_claim is not None and existing_claim.first_user_id != user.id:
        user.plan_tier = "expired"
        user.plan_started_at = ref
        user.plan_expires_at = ref
        user.max_inboxes = 0
        user.trial_days_granted = 0
        user.trial_eligible = False
        await db.flush()
        return False

    trial_cfg = PLAN_CONFIG["trial"]
    user.plan_tier = "trial"
    user.plan_started_at = ref
    user.plan_expires_at = ref + timedelta(days=int(trial_cfg["duration_days"]))
    user.max_inboxes = int(trial_cfg["max_inboxes"])
    user.trial_days_granted = int(trial_cfg["duration_days"])
    user.trial_eligible = True
    await db.flush()

    if existing_claim is None:
        db.add(
            TrialIdentityClaim(
                canonical_email_hash=canonical_hash,
                oauth_provider=oauth_provider,
                oauth_sub_hash=sub_hash,
                first_user_id=user.id,
                claimed_at=ref,
            )
        )
        await db.flush()
    return True


def get_plan_limits(plan_tier: str | None, *, expired: bool = False, is_admin_user: bool = False) -> dict[str, Any]:
    if is_admin_user:
        cfg = PLAN_CONFIG["admin_unlimited"]
    elif expired or (plan_tier or "").strip().lower() == "expired":
        cfg = PLAN_CONFIG["expired"]
    else:
        key = (plan_tier or "trial").strip().lower()
        cfg = PLAN_CONFIG.get(key) or PLAN_CONFIG["trial"]
    return {
        "max_inboxes": int(cfg["max_inboxes"]),
        "max_emails_limit": int(cfg["max_emails_limit"]),
        "max_contacts_limit": int(cfg["max_contacts_limit"]),
        "emails_period": str(cfg["emails_period"]),
    }

# Read-only formatting fallback so historical ledger/receipt rows never crash
LEGACY_PLAN_DISPLAY_NAMES: dict[str, str] = {
    "mega_3yr": "3-Year Plan (Legacy)",
}


def get_plan_display_name(plan_tier: str | None) -> str:
    key = (plan_tier or "").strip().lower()
    if key in PLAN_CONFIG:
        return str(PLAN_CONFIG[key]["name"])
    if key in LEGACY_PLAN_DISPLAY_NAMES:
        return LEGACY_PLAN_DISPLAY_NAMES[key]
    return plan_tier or "Unknown"


is_billing_admin = is_super_admin


def format_usd_cents(cents: int) -> str:
    return f"${(int(cents or 0) / 100):.2f} USD"


def get_razorpay_credentials() -> tuple[str, str, str]:
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    return key_id, key_secret, webhook_secret


def is_razorpay_live_collection_enabled() -> bool:
    return os.getenv("RAZORPAY_LIVE_COLLECTION_ENABLED", "false").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def get_razorpay_checkout_mode(key_id: str | None = None, key_secret: str | None = None) -> str:
    """Return checkout posture: disabled, test_only, live_blocked, or live_enabled."""
    if key_id is None or key_secret is None:
        k_id, k_sec, _ = get_razorpay_credentials()
    else:
        k_id, k_sec = (key_id or "").strip(), (key_secret or "").strip()
    if not k_id or not k_sec:
        return "disabled"
    if k_id.startswith("rzp_live_"):
        return "live_enabled" if is_razorpay_live_collection_enabled() else "live_blocked"
    return "test_only"


def ensure_user_billing_defaults(user: User, now: datetime | None = None) -> None:
    """Ensure super-admins hold unlimited access and new users get 14-day trial defaults without altering existing expirations."""
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        user.is_admin = True
        user.role = "admin"
        user.plan_tier = "admin_unlimited"
        user.max_inboxes = 9999
        user.plan_expires_at = None
        if not getattr(user, "plan_started_at", None):
            user.plan_started_at = getattr(user, "created_at", None) or ref
        return
    if getattr(user, "is_admin", None) is None:
        user.is_admin = False
    if not getattr(user, "plan_tier", None) or user.plan_tier == "admin_unlimited":
        user.plan_tier = "trial"
    if not getattr(user, "plan_started_at", None):
        user.plan_started_at = getattr(user, "created_at", None) or ref
    if not getattr(user, "plan_expires_at", None):
        days = int(getattr(user, "trial_days_granted", None) or PLAN_CONFIG["trial"]["duration_days"])
        user.plan_expires_at = user.plan_started_at + timedelta(days=days)
    if getattr(user, "max_inboxes", None) is None:
        plan = PLAN_CONFIG.get(user.plan_tier, PLAN_CONFIG["trial"])
        user.max_inboxes = int(plan["max_inboxes"])


def get_send_quota_window(user: User, now: datetime | None = None) -> tuple[datetime | None, datetime | None]:
    """Return (cycle_start_utc, cycle_reset_utc) for monthly or lifetime-trial send counting."""
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        return None, None
    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    if tier == "trial" or tier == "expired":
        return getattr(user, "plan_started_at", None) or getattr(user, "created_at", None), getattr(user, "plan_expires_at", None)

    anchor = getattr(user, "plan_started_at", None) or getattr(user, "created_at", None) or ref
    if ref < anchor:
        return anchor, anchor + timedelta(days=30)
    elapsed_seconds = max(0.0, (ref - anchor).total_seconds())
    cycle_idx = int(elapsed_seconds // (30 * 86400))
    cycle_start = anchor + timedelta(days=30 * cycle_idx)
    cycle_end = cycle_start + timedelta(days=30)
    exp = getattr(user, "plan_expires_at", None)
    if exp is not None and exp < cycle_end:
        cycle_end = exp
    return cycle_start, cycle_end


def is_user_plan_expired(user: User, now: datetime | None = None) -> bool:
    if is_super_admin(user):
        return False
    ref = now or time_provider.utcnow()
    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    if tier == "expired":
        return True
    exp = getattr(user, "plan_expires_at", None)
    if exp is not None and ref > exp:
        return True
    return False


def compute_billing_snapshot(
    user: User,
    used_inboxes: int,
    now: datetime | None = None,
    *,
    used_sends: int = 0,
    used_contacts: int = 0,
) -> dict[str, Any]:
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        started = getattr(user, "plan_started_at", None) or getattr(user, "created_at", None)
        plan_meta = PLAN_CONFIG["admin_unlimited"]
        return {
            "plan_tier": "admin_unlimited",
            "plan_name": plan_meta["name"],
            "plan_started_at": started.isoformat() + "Z" if started else None,
            "plan_expires_at": None,
            "days_remaining": None,
            "hours_remaining": None,
            "is_expired": False,
            "expiring_soon": False,
            "max_inboxes": 9999,
            "used_inboxes": int(used_inboxes),
            "used_sends": int(used_sends),
            "max_emails_limit": int(plan_meta["max_emails_limit"]),
            "emails_period": "unlimited",
            "sends_reset_at": None,
            "used_contacts": int(used_contacts),
            "max_contacts_limit": int(plan_meta["max_contacts_limit"]),
            "razorpay_subscription_id": getattr(user, "razorpay_subscription_id", None),
            "subscription_status": getattr(user, "subscription_status", None),
            "is_admin": True,
            "is_super_admin": True,
            "is_billing_admin": True,
        }

    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    exp = getattr(user, "plan_expires_at", None)
    started = getattr(user, "plan_started_at", None) or getattr(user, "created_at", None)
    expired = is_user_plan_expired(user, ref)
    effective_tier = "expired" if expired else tier
    plan_meta = PLAN_CONFIG.get(effective_tier)
    plan_name = get_plan_display_name(effective_tier)
    limits = get_plan_limits(effective_tier, expired=expired, is_admin_user=False)
    default_max_inboxes = int(limits["max_inboxes"])

    days_remaining = 0
    hours_remaining = 0
    if exp is not None and exp > ref:
        delta = exp - ref
        hours_remaining = max(0, int(delta.total_seconds() // 3600))
        days_remaining = max(1 if delta.total_seconds() > 0 else 0, int((delta.total_seconds() + 86399) // 86400))

    max_inboxes = 0 if expired else max(int(getattr(user, "max_inboxes", None) or default_max_inboxes), default_max_inboxes)
    _, cycle_reset = get_send_quota_window(user, ref)
    return {
        "plan_tier": effective_tier,
        "plan_name": plan_name,
        "plan_started_at": started.isoformat() + "Z" if started else None,
        "plan_expires_at": exp.isoformat() + "Z" if exp else None,
        "days_remaining": days_remaining,
        "hours_remaining": hours_remaining,
        "is_expired": expired,
        "expiring_soon": (not expired) and days_remaining <= 5,
        "max_inboxes": max_inboxes,
        "used_inboxes": int(used_inboxes),
        "used_sends": int(used_sends),
        "max_emails_limit": int(limits["max_emails_limit"]),
        "emails_period": limits["emails_period"],
        "sends_reset_at": cycle_reset.isoformat() + "Z" if cycle_reset else None,
        "used_contacts": int(used_contacts),
        "max_contacts_limit": int(limits["max_contacts_limit"]),
        "razorpay_subscription_id": getattr(user, "razorpay_subscription_id", None),
        "subscription_status": getattr(user, "subscription_status", None),
        "is_admin": False,
        "is_super_admin": False,
        "is_billing_admin": False,
    }


async def count_user_inboxes(db: AsyncSession, user: User) -> int:
    stmt = select(func.count(Inbox.id)).where(
        owner_clause(Inbox, user),
        Inbox.is_deleted.isnot(True),
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def count_user_emails_sent(
    db: AsyncSession,
    user: User,
    now: datetime | None = None,
) -> int:
    """Count outbound emails sent by *user* within the active trial or monthly cycle."""
    ref = now or time_provider.utcnow()
    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    stmt = (
        select(func.count(EmailLog.id))
        .select_from(EmailLog)
        .join(Campaign, EmailLog.campaign_id == Campaign.id)
        .where(Campaign.owner_id == user.id)
    )
    if tier != "trial" and not is_super_admin(user):
        cycle_start, _ = get_send_quota_window(user, ref)
        if cycle_start is not None:
            stmt = stmt.where(EmailLog.sent_at >= cycle_start)
    return int((await db.execute(stmt)).scalar() or 0)


async def count_user_active_contacts(db: AsyncSession, user: User) -> int:
    """Count active contacts (leads not unsubscribed/bounced/invalid) owned by *user*."""
    stmt = select(func.count(Lead.id)).where(
        owner_clause(Lead, user),
        or_(
            Lead.status.is_(None),
            Lead.status.notin_(["unsubscribed", "bounced", "invalid"]),
        ),
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def get_user_usage_counters(
    db: AsyncSession,
    user: User,
    now: datetime | None = None,
) -> dict[str, Any]:
    ref = now or time_provider.utcnow()
    used_inboxes = await count_user_inboxes(db, user)
    used_sends = await count_user_emails_sent(db, user, ref)
    used_contacts = await count_user_active_contacts(db, user)
    return compute_billing_snapshot(
        user,
        used_inboxes,
        ref,
        used_sends=used_sends,
        used_contacts=used_contacts,
    )


async def enforce_inbox_quota(
    db: AsyncSession,
    user: User,
    *,
    allow_existing: bool = False,
) -> None:
    """Enforce plan expiry and inbox cap with HTTP 402 Payment Required."""
    if is_super_admin(user):
        return
    now = time_provider.utcnow()
    if is_user_plan_expired(user, now):
        raise HTTPException(
            status_code=402,
            detail="Your sellGym plan has expired. Upgrade in Billing to connect or add inboxes.",
        )
    if allow_existing:
        return
    used = await count_user_inboxes(db, user)
    limits = get_plan_limits(user.plan_tier, is_admin_user=False)
    max_allowed = max(int(getattr(user, "max_inboxes", 0) or 0), int(limits["max_inboxes"]))
    if used >= max_allowed:
        plan_name = get_plan_display_name(user.plan_tier)
        raise HTTPException(
            status_code=402,
            detail=(
                f"Inbox limit reached ({used}/{max_allowed} used on your "
                f"{plan_name} plan). Upgrade in Billing for higher inbox capacity."
            ),
        )


async def enforce_contact_quota(
    db: AsyncSession,
    user: User,
    *,
    adding_count: int = 1,
    now: datetime | None = None,
) -> None:
    """Enforce plan expiry and active contact quota before creating or importing leads."""
    if is_super_admin(user):
        return
    ref = now or time_provider.utcnow()
    if is_user_plan_expired(user, ref):
        raise HTTPException(
            status_code=402,
            detail="Your sellGym plan has expired. Upgrade in Billing to add or import new contacts.",
        )
    if adding_count <= 0:
        return
    limits = get_plan_limits(user.plan_tier, is_admin_user=False)
    max_contacts = int(limits["max_contacts_limit"])
    used_contacts = await count_user_active_contacts(db, user)
    if used_contacts + int(adding_count) > max_contacts:
        remaining = max(0, max_contacts - used_contacts)
        plan_name = get_plan_display_name(user.plan_tier)
        raise HTTPException(
            status_code=402,
            detail=(
                f"Active contact limit reached ({used_contacts:,}/{max_contacts:,} used on your "
                f"{plan_name} plan; {remaining:,} slot(s) remaining). Upgrade in Billing to scale your contacts."
            ),
        )


async def check_send_quota(
    db: AsyncSession,
    user: User,
    *,
    now: datetime | None = None,
) -> tuple[bool, str, int, int]:
    """Return (allowed, reason, used_sends, max_sends) without throwing."""
    if is_super_admin(user):
        return True, "", 0, 9999999
    ref = now or time_provider.utcnow()
    if is_user_plan_expired(user, ref):
        return False, "plan_expired", 0, 0
    limits = get_plan_limits(user.plan_tier, is_admin_user=False)
    max_sends = int(limits["max_emails_limit"])
    used_sends = await count_user_emails_sent(db, user, ref)
    if used_sends >= max_sends:
        return False, "send_quota_exceeded", used_sends, max_sends
    return True, "", used_sends, max_sends


async def enforce_send_quota_or_raise(
    db: AsyncSession,
    user: User,
    *,
    now: datetime | None = None,
) -> None:
    """Enforce send quota on manual/campaign start actions with HTTP 402."""
    allowed, reason, used, limit = await check_send_quota(db, user, now=now)
    if allowed:
        return
    if reason == "plan_expired":
        raise HTTPException(
            status_code=402,
            detail="Your sellGym plan has expired. Upgrade in Billing to launch active campaigns.",
        )
    plan_name = get_plan_display_name(user.plan_tier)
    raise HTTPException(
        status_code=402,
        detail=(
            f"Monthly/trial email send limit reached ({used:,}/{limit:,} sent on your {plan_name} plan). "
            "Upgrade in Billing to continue sending."
        ),
    )


async def soft_pause_expired_user_campaigns(
    db: AsyncSession,
    user: User,
    now: datetime | None = None,
) -> int:
    """Expire *user* if past plan_expires_at and soft-pause active campaigns."""
    if is_super_admin(user):
        return 0
    ref = now or time_provider.utcnow()
    if not is_user_plan_expired(user, ref):
        return 0
    if user.plan_tier != "expired":
        user.plan_tier = "expired"

    camp_stmt = select(Campaign).where(
        Campaign.owner_id == user.id,
        (Campaign.paused.is_(False)) | (Campaign.status == "active"),
    )
    campaigns = list((await db.execute(camp_stmt)).scalars().all())
    paused_count = 0
    camp_ids: list[int] = []
    for camp in campaigns:
        camp.paused = True
        camp.status = "paused_billing"
        camp_ids.append(camp.id)
        paused_count += 1

    if camp_ids:
        cl_ids = list(
            (
                await db.execute(
                    select(CampaignLead.id).where(CampaignLead.campaign_id.in_(camp_ids))
                )
            ).scalars().all()
        )
        if cl_ids:
            await db.execute(
                delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids))
            )
    await db.flush()
    return paused_count


def verify_razorpay_payment_signature(
    order_id: str,
    payment_id: str,
    signature: str,
    key_secret: str,
) -> bool:
    if not (order_id and payment_id and signature and key_secret):
        return False
    expected = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def verify_razorpay_subscription_signature(
    payment_id: str,
    subscription_id: str,
    signature: str,
    key_secret: str,
) -> bool:
    """Verify Razorpay Subscription checkout signature: HMAC-SHA256(payment_id + '|' + subscription_id)."""
    if not (payment_id and subscription_id and signature and key_secret):
        return False
    expected = hmac.new(
        key_secret.encode("utf-8"),
        f"{payment_id}|{subscription_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


async def create_razorpay_subscription(
    *,
    plan_id: str,
    user: User,
    total_count: int = 120,
    notes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a recurring Razorpay Subscription for a configured Razorpay Plan ID."""
    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(503, "Razorpay API credentials are not configured.")
    if not plan_id:
        raise HTTPException(400, "Razorpay Plan ID is not configured for this plan tier.")

    payload: dict[str, Any] = {
        "plan_id": plan_id,
        "total_count": max(1, int(total_count)),
        "customer_notify": 1,
        "notes": {
            "user_id": str(user.id),
            "email": user.email,
            **(notes or {}),
        },
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://api.razorpay.com/v1/subscriptions",
            auth=(key_id, key_secret),
            json=payload,
        )
    if resp.status_code >= 400:
        raise HTTPException(502, f"Unable to initialize Razorpay subscription: {resp.text[:250]}")
    return resp.json()


async def fetch_razorpay_subscription(subscription_id: str) -> dict[str, Any] | None:
    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret or not subscription_id:
        return None
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"https://api.razorpay.com/v1/subscriptions/{subscription_id}",
            auth=(key_id, key_secret),
        )
    if resp.status_code >= 400:
        return None
    return resp.json()


async def cancel_razorpay_subscription(
    subscription_id: str,
    *,
    cancel_at_cycle_end: bool = True,
) -> dict[str, Any]:
    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(503, "Razorpay API credentials are not configured.")
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"https://api.razorpay.com/v1/subscriptions/{subscription_id}/cancel",
            auth=(key_id, key_secret),
            json={"cancel_at_cycle_end": 1 if cancel_at_cycle_end else 0},
        )
    if resp.status_code >= 400:
        raise HTTPException(502, f"Unable to cancel Razorpay subscription: {resp.text[:250]}")
    return resp.json()


def verify_razorpay_webhook_signature(
    raw_body: bytes,
    header_signature: str,
    webhook_secret: str,
) -> bool:
    if not (raw_body and header_signature and webhook_secret):
        return False
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, header_signature.strip())


def hash_verification_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of a receipt verification token."""
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def get_receipt_raw_token(receipt: PaymentReceipt | None) -> str | None:
    """Resolve the raw verification token from memory, encrypted storage, or legacy rows."""
    if receipt is None:
        return None
    cached = getattr(receipt, "_raw_verification_token", None)
    if cached:
        return str(cached)
    enc_tok = getattr(receipt, "verification_token_enc", None)
    if enc_tok:
        return str(enc_tok)
    legacy_tok = getattr(receipt, "verification_token", None)
    stored_hash = getattr(receipt, "verification_token_hash", None)
    if legacy_tok and (not stored_hash or hash_verification_token(str(legacy_tok)) == stored_hash):
        # If verification_token itself equals the stored SHA-256 hash of another secret,
        # it is a hash-only row and not the raw token unless it was a legacy plaintext token.
        if not stored_hash or str(legacy_tok) != str(stored_hash):
            return str(legacy_tok)
    return None


async def find_receipt_by_token(
    db: AsyncSession,
    raw_token: str,
) -> tuple[PaymentReceipt, Payment, User] | None:
    """Lookup a receipt securely via SHA-256 token hash (with legacy fallback for unmigrated rows)."""
    token = (raw_token or "").strip()
    if len(token) < 12 or len(token) > 128:
        return None

    token_hash = hash_verification_token(token)
    row = (
        await db.execute(
            select(PaymentReceipt, Payment, User)
            .join(Payment, PaymentReceipt.payment_id == Payment.id)
            .join(User, PaymentReceipt.user_id == User.id)
            .where(PaymentReceipt.verification_token_hash == token_hash)
        )
    ).first()
    if row is not None:
        receipt, payment, user = row
        receipt._raw_verification_token = token
        return receipt, payment, user

    # Legacy fallback strictly for rows where verification_token_hash is not yet populated
    legacy_row = (
        await db.execute(
            select(PaymentReceipt, Payment, User)
            .join(Payment, PaymentReceipt.payment_id == Payment.id)
            .join(User, PaymentReceipt.user_id == User.id)
            .where(
                PaymentReceipt.verification_token_hash.is_(None),
                PaymentReceipt.verification_token == token,
            )
        )
    ).first()
    if legacy_row is not None:
        receipt, payment, user = legacy_row
        if hmac.compare_digest(str(receipt.verification_token or ""), token):
            receipt._raw_verification_token = token
            return receipt, payment, user
    return None


async def fetch_razorpay_payment(
    payment_id: str,
    key_id: str,
    key_secret: str,
) -> dict[str, Any]:
    """Fetch authoritative payment record from Razorpay REST API."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(
            f"https://api.razorpay.com/v1/payments/{payment_id}",
            auth=(key_id, key_secret),
        )
    if resp.status_code != 200:
        log.error("Razorpay GET /v1/payments/%s returned %s: %s", payment_id, resp.status_code, resp.text[:250])
        raise HTTPException(502, "Unable to confirm payment status with Razorpay.")
    return dict(resp.json() or {})


async def capture_razorpay_payment(
    payment_id: str,
    amount_cents: int,
    currency: str,
    key_id: str,
    key_secret: str,
) -> dict[str, Any]:
    """Capture an authorized Razorpay payment when auto-capture has not yet settled."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"https://api.razorpay.com/v1/payments/{payment_id}/capture",
            auth=(key_id, key_secret),
            json={"amount": int(amount_cents), "currency": str(currency).upper()},
        )
    if resp.status_code not in (200, 201):
        log.error("Razorpay POST /v1/payments/%s/capture returned %s: %s", payment_id, resp.status_code, resp.text[:250])
        raise HTTPException(402, "Payment has not been captured.")
    return dict(resp.json() or {})


def validate_razorpay_payment_entity(
    entity: dict[str, Any],
    payment: Payment,
    *,
    require_captured: bool = True,
) -> str | None:
    """Validate order_id, amount, currency, refund state, and status against local Payment."""
    ent_order = str(entity.get("order_id") or "")
    if ent_order and ent_order != str(payment.razorpay_order_id):
        return "Razorpay order ID mismatch"
    try:
        ent_amount = int(entity.get("amount"))
    except (TypeError, ValueError):
        return "Missing or invalid payment amount"
    if ent_amount != int(payment.amount_usd_cents):
        return f"Payment amount mismatch ({ent_amount} != {payment.amount_usd_cents})"
    ent_currency = str(entity.get("currency") or "").upper()
    if ent_currency != str(payment.currency or "USD").upper():
        return f"Payment currency mismatch ({ent_currency} != {payment.currency})"
    ent_status = str(entity.get("status") or "").lower()
    if require_captured and ent_status != "captured":
        return f"Payment status is '{ent_status}', expected 'captured'"
    if entity.get("refund_status") or int(entity.get("amount_refunded") or 0) > 0:
        return "Payment has already been refunded"
    return None


async def activate_paid_plan_for_payment(
    db: AsyncSession,
    payment: Payment,
    *,
    razorpay_payment_id: str | None = None,
    razorpay_signature: str | None = None,
    now: datetime | None = None,
) -> tuple[PaymentReceipt, list[int]]:
    """Idempotently capture *payment*, extend/upgrade User plan, resume paused_billing campaigns, and issue receipt."""
    ref = now or time_provider.utcnow()

    if payment.status in ("refunded", "failed"):
        raise HTTPException(409, f"Cannot activate a {payment.status} payment")

    existing_receipt = (
        await db.execute(select(PaymentReceipt).where(PaymentReceipt.payment_id == payment.id))
    ).scalar_one_or_none()
    if payment.status == "captured" and existing_receipt is not None:
        return existing_receipt, []

    plan = PLAN_CONFIG.get(payment.plan_tier)
    if not plan or not plan.get("paid"):
        raise HTTPException(400, f"Invalid paid plan tier '{payment.plan_tier}'")

    if int(payment.amount_usd_cents or 0) != int(plan["amount_usd_cents"]) or str(payment.currency or "").upper() != "USD":
        raise HTTPException(400, "Payment amount or currency does not match plan configuration")

    user = await db.get(User, payment.user_id)
    if user is None:
        raise HTTPException(404, "Payment owner account not found")

    base = user.plan_expires_at if (user.plan_expires_at and user.plan_expires_at > ref) else ref
    period_end = base + timedelta(days=int(plan["duration_days"]))

    payment.status = "captured"
    payment.captured_at = payment.captured_at or ref
    if razorpay_payment_id:
        payment.razorpay_payment_id = razorpay_payment_id
    if razorpay_signature:
        payment.razorpay_signature = razorpay_signature
    payment.billing_period_start = base
    payment.billing_period_end = period_end

    if not is_super_admin(user):
        user.plan_tier = payment.plan_tier
        user.plan_started_at = ref
        user.plan_expires_at = period_end
        user.max_inboxes = int(plan["max_inboxes"])

    # Auto-resume campaigns paused specifically due to billing expiration.
    paused_billing_camps = list(
        (
            await db.execute(
                select(Campaign).where(
                    Campaign.owner_id == user.id,
                    Campaign.status == "paused_billing",
                )
            )
        ).scalars().all()
    )
    resumed_campaign_ids: list[int] = []
    for camp in paused_billing_camps:
        camp.paused = False
        camp.status = "active"
        resumed_campaign_ids.append(camp.id)

    await db.flush()

    receipt = existing_receipt
    if receipt is None:
        raw_token = secrets.token_hex(32)
        token_hash = hash_verification_token(raw_token)
        receipt_number = f"SG-{ref.year}-{100 + int(payment.id):06d}"
        receipt = PaymentReceipt(
            payment_id=payment.id,
            user_id=user.id,
            receipt_number=receipt_number,
            verification_token=token_hash,
            verification_token_hash=token_hash,
            verification_token_enc=raw_token,
            issued_at=ref,
            pdf_url=f"/api/billing/receipts/{raw_token}/pdf",
        )
        receipt._raw_verification_token = raw_token
        db.add(receipt)
        await db.flush()

    return receipt, resumed_campaign_ids


async def apply_refund_for_payment(
    db: AsyncSession,
    payment: Payment,
    *,
    refund_id: str | None = None,
    now: datetime | None = None,
) -> int:
    """Record refund on *payment*, update/revoke entitlement if needed, and return paused campaign count."""
    ref = now or time_provider.utcnow()
    payment.status = "refunded"
    payment.refunded_at = payment.refunded_at or ref
    if refund_id:
        payment.refund_id = refund_id

    user = await db.get(User, payment.user_id)
    if user is None or is_super_admin(user):
        await db.flush()
        return 0

    other_active = (
        await db.execute(
            select(Payment)
            .where(
                Payment.user_id == user.id,
                Payment.id != payment.id,
                Payment.status == "captured",
                Payment.billing_period_end.is_not(None),
                Payment.billing_period_end > ref,
            )
            .order_by(desc(Payment.billing_period_end), desc(Payment.id))
            .limit(1)
        )
    ).scalar_one_or_none()

    if other_active is not None:
        plan = PLAN_CONFIG.get(other_active.plan_tier, PLAN_CONFIG["monthly"])
        user.plan_tier = other_active.plan_tier
        user.plan_expires_at = other_active.billing_period_end
        user.max_inboxes = int(plan["max_inboxes"])
        await db.flush()
        return 0

    user.plan_tier = "expired"
    user.max_inboxes = 0
    user.plan_expires_at = ref
    paused = await soft_pause_expired_user_campaigns(db, user, ref)
    await db.flush()
    return paused


async def apply_failure_for_payment(
    db: AsyncSession,
    payment: Payment,
    *,
    reason: str | None = None,
) -> bool:
    """Transition an uncaptured payment to 'failed' without clobbering captured/refunded orders."""
    if payment.status in ("captured", "refunded"):
        return False
    payment.status = "failed"
    if reason:
        payment.failure_reason = str(reason)[:500]
    await db.flush()
    return True


def _verify_receipt_url(raw_token: str) -> str:
    base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    return f"{base}/verify/receipt/{raw_token}"


def generate_qr_png_bytes(url: str) -> bytes:
    """Render a crisp PNG QR code for *url* using segno (with empty fallback if missing)."""
    try:
        import segno

        qr = segno.make(url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="png", scale=6, border=2, dark="#062056", light="#ffffff")
        return buf.getvalue()
    except Exception as exc:
        log.warning("Could not render QR PNG via segno: %s", exc)
        return b""


def generate_qr_svg_data_uri(url: str) -> str:
    try:
        import segno

        qr = segno.make(url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=4, border=2, dark="#062056", light="#ffffff")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"
    except Exception:
        return ""


def _draw_sellgym_pdf_logo(pdf, x: float, y: float) -> None:
    """Render the sellGym dual-node S emblem in crisp vector graphics."""
    # Navy node-ring backdrop + lime S-curve accents matching BrandLogo.jsx
    pdf.set_draw_color(226, 236, 255)
    pdf.set_line_width(1.8)
    # Upper S arc & lower S arc
    pdf.line(x + 2, y + 4, x + 11, y + 4)
    pdf.line(x + 2, y + 4, x + 2, y + 8)
    pdf.line(x + 2, y + 8, x + 10, y + 8)
    pdf.line(x + 10, y + 8, x + 10, y + 12)
    pdf.line(x + 2, y + 12, x + 10, y + 12)
    # Signature #84F500 nodes
    pdf.set_fill_color(132, 245, 0)
    pdf.set_draw_color(6, 24, 61)
    pdf.set_line_width(0.5)
    for cx, cy in ((x + 11, y + 4), (x + 2, y + 8), (x + 2, y + 12)):
        pdf.ellipse(cx - 1.6, cy - 1.6, 3.2, 3.2, "DF")


def generate_receipt_pdf_bytes(
    receipt: PaymentReceipt,
    payment: Payment,
    user: User,
    *,
    raw_token: str | None = None,
    include_customer_email: bool = False,
) -> bytes:
    """Build a branded sellGym PDF receipt containing customer, plan, USD total, and QR code."""
    plan = PLAN_CONFIG.get(payment.plan_tier, {})
    plan_name = get_plan_display_name(payment.plan_tier)
    resolved_token = raw_token or get_receipt_raw_token(receipt)
    verify_url = _verify_receipt_url(resolved_token) if resolved_token else _verify_receipt_url("unavailable")
    qr_png = generate_qr_png_bytes(verify_url) if resolved_token else b""
    status_upper = str(payment.status or "captured").upper()
    is_refunded = status_upper == "REFUNDED"
    customer_display = (
        f"{user.username} ({user.email})" if include_customer_email else f"{mask_email(user.email)}"
    )

    try:
        from fpdf import FPDF

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        # Header banner
        pdf.set_fill_color(6, 32, 86)  # #062056
        pdf.rect(0, 0, 210, 36, "F")
        _draw_sellgym_pdf_logo(pdf, 15, 9)

        # Wordmark "sellGym"
        pdf.set_font("Helvetica", "B", 20)
        pdf.set_text_color(255, 255, 255)
        pdf.set_xy(31, 10)
        pdf.cell(15, 10, "sell", ln=False)
        pdf.set_text_color(132, 245, 0)  # #84F500
        pdf.cell(6, 10, "G", ln=False)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(40, 10, "ym", ln=False)

        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(203, 213, 225)
        pdf.set_xy(31, 20)
        pdf.cell(105, 6, "Sales, on autopilot. | Official Payment Receipt", ln=False)

        pdf.set_xy(135, 11)
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(132, 245, 0)
        pdf.cell(60, 7, receipt.receipt_number, align="R")
        pdf.set_xy(135, 19)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(60, 6, "REFUNDED / REVERSED" if is_refunded else "VERIFIED RECEIPT", align="R")

        y_cursor = 44
        if is_refunded:
            pdf.set_fill_color(254, 226, 226)
            pdf.set_draw_color(220, 38, 38)
            pdf.set_xy(15, y_cursor)
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(153, 27, 27)
            pdf.cell(180, 10, "  NOTICE: THIS PAYMENT WAS REFUNDED / REVERSED AND IS NO LONGER ACTIVE", border=1, fill=True, ln=True)
            y_cursor += 14

        pdf.set_text_color(25, 35, 55)
        pdf.set_xy(15, y_cursor)
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 8, "Official Payment Receipt (USD)", ln=True)

        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(80, 95, 115)
        pay_dt = getattr(payment, "captured_at", None) or receipt.issued_at
        paid_str = pay_dt.strftime("%Y-%m-%d %H:%M UTC") if pay_dt else "—"
        issued_str = receipt.issued_at.strftime("%Y-%m-%d %H:%M UTC") if receipt.issued_at else "—"
        pdf.cell(0, 6, f"Payment Date: {paid_str}  |  Receipt Issued: {issued_str}", ln=True)
        pdf.ln(5)

        period_start = payment.billing_period_start.strftime("%Y-%m-%d") if payment.billing_period_start else "—"
        period_end = payment.billing_period_end.strftime("%Y-%m-%d") if payment.billing_period_end else "—"
        max_inb = plan.get("max_inboxes", 5)
        rows = [
            ("Receipt Number", receipt.receipt_number),
            ("Customer", customer_display),
            ("Purchased Plan", f"{plan_name} (Up to {max_inb} inboxes)"),
            ("Billing Period", f"{period_start} to {period_end}"),
            ("Amount & Currency", format_usd_cents(payment.amount_usd_cents)),
            ("Payment Status", "REFUNDED / REVERSED" if is_refunded else status_upper),
            ("Payment Provider", "Razorpay"),
            ("Payment Reference", payment.razorpay_payment_id or payment.razorpay_order_id),
            ("Order Reference", payment.razorpay_order_id),
        ]
        if is_refunded and getattr(payment, "refunded_at", None):
            rows.append(("Refunded Date", payment.refunded_at.strftime("%Y-%m-%d %H:%M UTC")))

        pdf.set_draw_color(226, 232, 240)
        for label, val in rows:
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(6, 32, 86)
            pdf.cell(50, 8, f"{label}:", border="B")
            pdf.set_font("Helvetica", "", 10)
            if label == "Payment Status" and is_refunded:
                pdf.set_text_color(185, 28, 28)
            else:
                pdf.set_text_color(30, 41, 59)
            pdf.cell(0, 8, str(val), border="B", ln=True)

        pdf.ln(9)
        if qr_png:
            qr_stream = io.BytesIO(qr_png)
            y_pos = pdf.get_y()
            pdf.image(qr_stream, x=15, y=y_pos, w=34, h=34)
            pdf.set_xy(54, y_pos + 3)
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(6, 32, 86)
            pdf.cell(0, 6, "Cryptographic QR Receipt Verification", ln=True)
            pdf.set_x(54)
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(71, 85, 105)
            pdf.multi_cell(
                140,
                4.8,
                f"Scan this QR code or open the official sellGym verification URL:\n{verify_url}\n"
                "Verification status is validated live against sellGym payment records.",
            )
            pdf.set_y(max(pdf.get_y(), y_pos + 38))

        pdf.ln(8)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(0, 5, f"sellGym · Support: {SUPPORT_EMAIL} · https://www.sellgym.in", ln=True)

        raw_pdf = pdf.output()
        return bytes(raw_pdf) if isinstance(raw_pdf, (bytes, bytearray)) else str(raw_pdf).encode("latin1")
    except Exception as exc:
        log.warning("fpdf2 receipt PDF fallback triggered: %s", exc)
        # Minimal valid single-page PDF fallback so download always succeeds even without optional deps.
        text_line = (
            f"sellGym Receipt {receipt.receipt_number} | {customer_display} | "
            f"{plan_name} | {format_usd_cents(payment.amount_usd_cents)} | {status_upper} | Verify: {verify_url}"
        ).replace("(", "[").replace(")", "]")
        stream = f"BT /F1 11 Tf 36 740 Td ({text_line[:180]}) Tj ET".encode("latin1", errors="replace")
        objs = [
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
            f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
            b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        ]
        out = bytearray(b"%PDF-1.4\n")
        offsets = []
        for obj in objs:
            offsets.append(len(out))
            out.extend(obj)
        xref_start = len(out)
        out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF".encode("ascii"))
        return bytes(out)


def _send_smtp_html_email_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    inline_images: list[tuple[str, bytes, str]] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> bool:
    return _shared_send_smtp_html_email_sync(
        to_email=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        from_name="sellGym Billing",
        reply_to=SUPPORT_EMAIL,
        inline_images=inline_images,
        attachments=attachments,
        prefer_auth=False,
    )


async def send_payment_receipt_email(
    receipt: PaymentReceipt,
    payment: Payment,
    user: User,
) -> bool:
    if str(payment.status or "").lower() != "captured":
        return False

    plan_name = get_plan_display_name(payment.plan_tier)
    raw_token = get_receipt_raw_token(receipt)
    base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    verify_url = _verify_receipt_url(raw_token) if raw_token else f"{base}/billing"
    pdf_download_url = (
        f"{base}/api/billing/receipts/{raw_token}/pdf"
        if raw_token
        else f"{base}/api/billing/payments/{payment.id}/pdf"
    )
    qr_image_url = f"{base}/api/billing/receipts/{raw_token}/qr.png" if raw_token else ""
    period_start = payment.billing_period_start.strftime("%Y-%m-%d") if payment.billing_period_start else "—"
    period_end = payment.billing_period_end.strftime("%Y-%m-%d") if payment.billing_period_end else "—"
    amount_str = format_usd_cents(payment.amount_usd_cents)
    tx_ref = payment.razorpay_payment_id or payment.razorpay_order_id

    pdf_bytes = generate_receipt_pdf_bytes(
        receipt,
        payment,
        user,
        raw_token=raw_token,
        include_customer_email=True,
    )

    qr_html = (
        f'<img src="{qr_image_url}" alt="Receipt Verification QR Code" style="width:140px;height:140px;border:1px solid #e2e8f0;border-radius:10px;padding:6px;background:#fff;" />'
        if qr_image_url
        else ""
    )

    html = f"""
    <div style="font-family:Inter,Arial,sans-serif;background:#f8fafc;padding:28px;color:#0f172a;">
      <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;">
        <div style="background:#062056;padding:24px 28px;color:#ffffff;">
          <div style="font-size:22px;font-weight:800;letter-spacing:-0.02em;">sell<span style="color:#84F500;">G</span>ym</div>
          <div style="font-size:13px;color:#cbd5e1;margin-top:4px;">Official Payment Receipt · {receipt.receipt_number}</div>
        </div>
        <div style="padding:28px;">
          <h2 style="margin:0 0 8px;color:#062056;font-size:20px;">Thank you for upgrading your sellGym plan</h2>
          <p style="margin:0 0 20px;color:#475569;font-size:14px;">Your workspace is active with up to 5 connected inboxes and any paused campaigns have resumed automatically. Your PDF receipt is attached.</p>
          <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:24px;">
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Receipt Number</td><td style="padding:8px 0;font-weight:700;text-align:right;border-bottom:1px solid #f1f5f9;">{receipt.receipt_number}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Customer</td><td style="padding:8px 0;font-weight:600;text-align:right;border-bottom:1px solid #f1f5f9;">{user.email}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Plan</td><td style="padding:8px 0;font-weight:700;text-align:right;border-bottom:1px solid #f1f5f9;">{plan_name}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Billing Period</td><td style="padding:8px 0;text-align:right;border-bottom:1px solid #f1f5f9;">{period_start} – {period_end}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Amount Paid</td><td style="padding:8px 0;font-weight:800;color:#062056;text-align:right;border-bottom:1px solid #f1f5f9;">{amount_str}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;">Transaction Ref</td><td style="padding:8px 0;font-family:monospace;font-size:12px;text-align:right;">{tx_ref}</td></tr>
          </table>
          <div style="text-align:center;margin-bottom:20px;">
            <a href="{verify_url}" style="display:inline-block;background:#84F500;color:#062056;font-weight:800;text-decoration:none;padding:11px 20px;border-radius:10px;font-size:13px;margin-right:8px;">Verify QR Receipt</a>
            <a href="{pdf_download_url}" style="display:inline-block;background:#062056;color:#ffffff;font-weight:700;text-decoration:none;padding:11px 20px;border-radius:10px;font-size:13px;">Download PDF Receipt</a>
          </div>
          <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:16px;text-align:center;">
            {qr_html}
            <div style="font-size:12px;color:#475569;margin-top:10px;">
              Verify authenticity online anytime:<br/>
              <a href="{verify_url}" style="color:#0B2F70;font-weight:700;">{verify_url}</a>
            </div>
          </div>
          <p style="margin:20px 0 0;font-size:12px;color:#64748b;">Need help? Contact us at <a href="mailto:{SUPPORT_EMAIL}" style="color:#0B2F70;">{SUPPORT_EMAIL}</a>.</p>
        </div>
      </div>
    </div>
    """
    text_body = (
        f"sellGym Official Receipt {receipt.receipt_number}\n"
        f"Customer: {user.email}\nPlan: {plan_name}\n"
        f"Period: {period_start} - {period_end}\nAmount Paid: {amount_str}\n"
        f"Transaction Ref: {tx_ref}\nVerify online: {verify_url}\nDownload PDF: {pdf_download_url}\nSupport: {SUPPORT_EMAIL}\n"
    )
    return await asyncio.to_thread(
        _send_smtp_html_email_sync,
        to_email=user.email,
        subject=f"sellGym Payment Receipt {receipt.receipt_number} ({amount_str})",
        html_body=html,
        text_body=text_body,
        inline_images=None,
        attachments=[(f"sellGym-Receipt-{receipt.receipt_number}.pdf", pdf_bytes, "application/pdf")],
    )


async def _user_stats_recap(db: AsyncSession, user: User) -> tuple[int, int]:
    camp_ids = list(
        (await db.execute(select(Campaign.id).where(Campaign.owner_id == user.id))).scalars().all()
    )
    if not camp_ids:
        return 0, 0
    sent_count = int(
        (await db.execute(select(func.count(EmailLog.id)).where(EmailLog.campaign_id.in_(camp_ids)))).scalar() or 0
    )
    reply_count = int(
        (await db.execute(select(func.count(LeadReply.id)).where(LeadReply.campaign_id.in_(camp_ids)))).scalar() or 0
    )
    return sent_count, reply_count


async def _send_renewal_drip_email(
    db: AsyncSession,
    user: User,
    reminder_type: str,
    expires_at: datetime,
) -> bool:
    billing_url = f"{(settings.base_url or 'https://app.sellgym.in').rstrip('/')}/billing"
    sent_count, reply_count = await _user_stats_recap(db, user)
    exp_str = expires_at.strftime("%Y-%m-%d")

    if reminder_type == "T_MINUS_15D":
        subject = f"Your sellGym plan renews/expires on {exp_str} — Save 2 months with Yearly"
        headline = "15 days left on your current sellGym cycle"
        copy = (
            f"You've already sent <strong>{sent_count:,} emails</strong> and captured "
            f"<strong>{reply_count:,} replies</strong> in sellGym. Keep your outbound momentum running smoothly with "
            "<strong>Solo ($20.99/mo or $209/yr — 5 inboxes)</strong> or <strong>Agency ($49/mo or $490/yr — 10 inboxes)</strong>."
        )
    elif reminder_type == "T_MINUS_7D":
        subject = f"7 days left before active sellGym campaigns auto-pause ({exp_str})"
        headline = "7 days remaining on your sellGym plan"
        copy = (
            f"Your sellGym plan expires on <strong>{exp_str}</strong>. Active outbound sequences automatically soft-pause "
            "when a plan expires to protect your queue integrity. Upgrade or renew now (Solo from $20.99/mo or Agency from $49/mo) so follow-ups keep dispatching on schedule."
        )
    elif reminder_type == "T_MINUS_3D":
        subject = f"Urgent: Only 3 days left on your sellGym plan ({exp_str})"
        headline = "Action required: 3 days left before pause"
        copy = (
            f"Your sellGym access expires on <strong>{exp_str}</strong>. Upgrade or renew today to keep all connected inboxes "
            "and automated follow-up steps running without interruption."
        )
    else:  # EXPIRED_DAY_0
        subject = "Your sellGym plan has expired — active campaigns paused safely"
        headline = "Your sellGym plan expired today"
        copy = (
            "Your active outbound campaigns have been safely paused so no queued follow-ups are lost. "
            "You still have full read &amp; reply access to Unibox, Leads, and Analytics. Renew anytime to resume campaigns in one click."
        )

    html = f"""
    <div style="font-family:Inter,Arial,sans-serif;background:#f8fafc;padding:28px;color:#0f172a;">
      <div style="max-width:580px;margin:0 auto;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;">
        <div style="background:#062056;padding:22px 26px;color:#ffffff;">
          <div style="font-size:22px;font-weight:800;">sell<span style="color:#84F500;">G</span>ym</div>
        </div>
        <div style="padding:26px;">
          <h2 style="margin:0 0 10px;color:#062056;font-size:20px;">{headline}</h2>
          <p style="margin:0 0 18px;color:#475569;font-size:14px;line-height:1.6;">{copy}</p>
          <a href="{billing_url}" style="display:inline-block;background:#84F500;color:#062056;font-weight:800;text-decoration:none;padding:12px 22px;border-radius:10px;font-size:14px;">Manage Billing &amp; Renew →</a>
          <p style="margin:22px 0 0;font-size:12px;color:#64748b;">Questions? Reply or email <a href="mailto:{SUPPORT_EMAIL}" style="color:#0B2F70;">{SUPPORT_EMAIL}</a>.</p>
        </div>
      </div>
    </div>
    """
    text_body = f"sellGym — {headline}\n\nManage billing: {billing_url}\nSupport: {SUPPORT_EMAIL}\n"
    return await asyncio.to_thread(
        _send_smtp_html_email_sync,
        to_email=user.email,
        subject=subject,
        html_body=html,
        text_body=text_body,
    )


async def _record_and_send_reminder(
    db: AsyncSession,
    user: User,
    reminder_type: str,
    expires_snapshot: datetime,
    now: datetime,
) -> bool:
    exists_row = (
        await db.execute(
            select(BillingReminder.id).where(
                BillingReminder.user_id == user.id,
                BillingReminder.reminder_type == reminder_type,
                BillingReminder.plan_expires_at_snapshot == expires_snapshot,
            )
        )
    ).scalar_one_or_none()
    if exists_row is not None:
        return False

    reminder = BillingReminder(
        user_id=user.id,
        reminder_type=reminder_type,
        plan_expires_at_snapshot=expires_snapshot,
        sent_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(reminder)
            await db.flush()
    except IntegrityError:
        return False

    await _send_renewal_drip_email(db, user, reminder_type, expires_snapshot)
    return True


async def run_billing_lifecycle_sweep(
    db: AsyncSession,
    *,
    send_reminders: bool = True,
    now: datetime | None = None,
) -> dict[str, int]:
    """Enforce plan expiry (soft-pause campaigns) and dispatch pre-expiry renewal reminders."""
    ref = now or time_provider.utcnow()
    users = list((await db.execute(select(User).where(User.is_active.is_(True)))).scalars().all())

    expired_users = 0
    paused_campaigns = 0
    reminders_sent = 0

    for user in users:
        ensure_user_billing_defaults(user, ref)
        if is_super_admin(user):
            continue
        exp = user.plan_expires_at
        if exp is None:
            continue

        if ref > exp:
            was_expired = user.plan_tier == "expired"
            paused_now = await soft_pause_expired_user_campaigns(db, user, ref)
            if not was_expired or paused_now > 0:
                expired_users += 1
                paused_campaigns += paused_now
            if send_reminders:
                if await _record_and_send_reminder(db, user, "EXPIRED_DAY_0", exp, ref):
                    reminders_sent += 1
            continue

        if not send_reminders:
            continue

        seconds_left = (exp - ref).total_seconds()
        days_left = seconds_left / 86400.0
        reminder_type: str | None = None
        if 13.5 <= days_left <= 15.5:
            reminder_type = "T_MINUS_15D"
        elif 5.5 <= days_left <= 7.5:
            reminder_type = "T_MINUS_7D"
        elif 0.0 < days_left <= 3.5:
            reminder_type = "T_MINUS_3D"

        if reminder_type is not None:
            if await _record_and_send_reminder(db, user, reminder_type, exp, ref):
                reminders_sent += 1

    await db.commit()
    summary = {
        "expired_users": expired_users,
        "paused_campaigns": paused_campaigns,
        "reminders_sent": reminders_sent,
    }
    log.info("billing lifecycle sweep: %s", summary)
    return summary


async def run_billing_lifecycle_job() -> None:
    """APScheduler job entrypoint for expiry enforcement + renewal drip."""
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        try:
            await run_billing_lifecycle_sweep(db, send_reminders=True)
        except Exception:
            log.exception("Scheduled billing lifecycle job failed")
