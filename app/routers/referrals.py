"""Word-of-Mouth Growth Engine: Referrals, Viral Footer, Partners & Shareable Reports.

Implements all 6 loops cleanly using sellGym's existing PostgreSQL DB & tenant auth:
1. Passive "Sent safely with sellGym" footer link (on by default for trials, toggleable on paid).
2. Two-sided referral program ("Give 1 Month, Get 1 Month" — granted strictly after paid verification).
3. Domain Health Badge flywheel (links directly to /domain-check?ref=...).
4. Shareable Win-Moment copy (real aggregate metrics only, zero lead PII).
5. Agency / Client Read-Only Shareable Reports (/report/{token} — aggregate stats only, zero PII).
6. Founding Partner Program (20% recurring commission tracked for manual monthly PayPal payout).
"""
from __future__ import annotations

import datetime as dt
import os
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user, is_super_admin
from app.database import get_db
from app.models import (
    Campaign,
    EmailLog,
    LeadReply,
    ReferralEvent,
    ReferralProfile,
    SharedCampaignReport,
    User,
)
from app.time import utcnow
from app.transactional_email import mask_email

public_router = APIRouter(prefix="/api/public", tags=["referrals-public"])
router = APIRouter(prefix="/api/referrals", tags=["referrals"])
admin_router = APIRouter(prefix="/api/admin/referrals", tags=["referrals-admin"])

_SITE_URL = (os.getenv("PUBLIC_SITE_URL") or "https://www.sellgym.in").rstrip("/")
_APP_URL = (os.getenv("PUBLIC_APP_URL") or "https://app.sellgym.in").rstrip("/")


def _is_paid_user(user: User) -> bool:
    plan = (getattr(user, "plan_tier", None) or getattr(user, "subscription_tier", None) or "").lower()
    status = (getattr(user, "subscription_status", None) or "").lower()
    if status == "active" and plan and plan not in ("free", "trial"):
        return True
    return False


async def get_or_create_referral_profile(db: AsyncSession, user: User) -> ReferralProfile:
    row = (
        await db.execute(select(ReferralProfile).where(ReferralProfile.owner_id == user.id))
    ).scalar_one_or_none()
    if row is not None:
        return row
    code = f"SG-{secrets.token_hex(3).upper()}"
    row = ReferralProfile(
        owner_id=user.id,
        code=code,
        show_powered_by=not _is_paid_user(user),
        is_partner=False,
        partner_commission_pct=20,
    )
    db.add(row)
    await db.flush()
    return row


async def get_powered_by_url_for_owner(db: AsyncSession, owner_id: Optional[int]) -> Optional[str]:
    """Return the subtle referral footer URL if enabled for this owner (safe fail-open None)."""
    if not owner_id:
        return None
    prof = (
        await db.execute(select(ReferralProfile).where(ReferralProfile.owner_id == owner_id))
    ).scalar_one_or_none()
    if prof is not None:
        return f"{_SITE_URL}/?ref={prof.code}" if prof.show_powered_by else None
    user = await db.get(User, owner_id)
    if user is None:
        return None
    if _is_paid_user(user):
        return None
    prof = await get_or_create_referral_profile(db, user)
    return f"{_SITE_URL}/?ref={prof.code}"


class ReferralSettingsBody(BaseModel):
    show_powered_by: Optional[bool] = None
    paypal_payout_email: Optional[str] = Field(default=None, max_length=255)


class ClaimReferralBody(BaseModel):
    code: str = Field(..., min_length=4, max_length=32)


class ShareReportBody(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)


class PartnerToggleBody(BaseModel):
    is_partner: bool
    commission_pct: int = Field(default=20, ge=5, le=50)


@router.get("/me")
async def get_my_referrals(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prof = await get_or_create_referral_profile(db, user)
    await db.commit()

    events = (
        await db.execute(
            select(ReferralEvent)
            .where(ReferralEvent.referrer_user_id == user.id)
            .order_by(desc(ReferralEvent.created_at))
            .limit(100)
        )
    ).scalars().all()

    referred_ids = [e.referred_user_id for e in events]
    user_map: dict[int, User] = {}
    if referred_ids:
        u_rows = (await db.execute(select(User).where(User.id.in_(referred_ids)))).scalars().all()
        user_map = {u.id: u for u in u_rows}

    total_invited = len(events)
    paid_count = sum(1 for e in events if e.status in ("qualified_paid", "rewarded"))
    rewarded_count = sum(1 for e in events if e.status == "rewarded")

    # Fetch real aggregate win stats for Win-Moment sharing (zero lead PII)
    total_sent = int(
        (
            await db.execute(
                select(func.count(EmailLog.id))
                .join(Campaign, EmailLog.campaign_id == Campaign.id)
                .where(Campaign.owner_id == user.id)
            )
        ).scalar()
        or 0
    )
    total_human_replies = int(
        (
            await db.execute(
                select(func.count(LeadReply.id))
                .join(Campaign, LeadReply.campaign_id == Campaign.id)
                .where(Campaign.owner_id == user.id, LeadReply.classification == "HUMAN_REPLY")
            )
        ).scalar()
        or 0
    )

    reports = (
        await db.execute(
            select(SharedCampaignReport)
            .where(SharedCampaignReport.owner_id == user.id, SharedCampaignReport.is_active == True)  # noqa: E712
            .order_by(desc(SharedCampaignReport.created_at))
        )
    ).scalars().all()

    campaigns = (
        await db.execute(
            select(Campaign.id, Campaign.name)
            .where(Campaign.owner_id == user.id)
            .order_by(desc(Campaign.id))
            .limit(50)
        )
    ).all()

    invite_url = f"{_SITE_URL}/?ref={prof.code}"
    domain_check_url = f"{_APP_URL}/domain-check?ref={prof.code}"

    return {
        "code": prof.code,
        "invite_url": invite_url,
        "domain_check_url": domain_check_url,
        "show_powered_by": bool(prof.show_powered_by),
        "is_paid": _is_paid_user(user),
        "is_partner": bool(prof.is_partner),
        "partner_commission_pct": int(prof.partner_commission_pct or 20),
        "paypal_payout_email": prof.paypal_payout_email,
        "stats": {
            "invited": total_invited,
            "qualified_paid": paid_count,
            "rewarded": rewarded_count,
            "free_months_earned": rewarded_count,
            "agency_unlock_progress": min(paid_count, 3),
        },
        "win_moment": {
            "total_sent": total_sent,
            "genuine_human_replies": total_human_replies,
            "share_text": (
                f"We've sent {total_sent} follow-ups and tracked {total_human_replies} genuine human replies "
                f"safely inside sellGym — zero manual chasing, auto-stop on reply, and clean unsubscribe compliance. "
                f"Try 14 days free: {invite_url}"
            ),
        },
        "referrals": [
            {
                "id": e.id,
                "referred_email_masked": mask_email(user_map[e.referred_user_id].email) if e.referred_user_id in user_map else "***",
                "status": e.status,
                "reward_note": e.reward_note,
                "created_at": e.created_at.isoformat() + "Z" if e.created_at else None,
                "reward_granted_at": e.reward_granted_at.isoformat() + "Z" if e.reward_granted_at else None,
            }
            for e in events
        ],
        "campaigns": [{"id": c[0], "name": c[1]} for c in campaigns],
        "shared_reports": [
            {
                "id": r.id,
                "campaign_id": r.campaign_id,
                "title": r.title,
                "token": r.token,
                "share_url": f"{_APP_URL}/report/{r.token}",
                "created_at": r.created_at.isoformat() + "Z" if r.created_at else None,
            }
            for r in reports
        ],
    }


@router.patch("/settings")
async def update_referral_settings(
    payload: ReferralSettingsBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    prof = await get_or_create_referral_profile(db, user)
    if payload.show_powered_by is not None:
        prof.show_powered_by = bool(payload.show_powered_by)
    if payload.paypal_payout_email is not None:
        clean = payload.paypal_payout_email.strip().lower()
        if clean and "@" not in clean:
            raise HTTPException(400, "Enter a valid PayPal payout email address.")
        prof.paypal_payout_email = clean or None
    await db.commit()
    return {
        "ok": True,
        "show_powered_by": bool(prof.show_powered_by),
        "paypal_payout_email": prof.paypal_payout_email,
    }


@router.post("/claim")
async def claim_referral_code(
    payload: ClaimReferralBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Attribute the currently signed-in user to a referrer code (once, no self-referral)."""
    code = payload.code.strip().upper()
    existing = (
        await db.execute(select(ReferralEvent).where(ReferralEvent.referred_user_id == user.id))
    ).scalar_one_or_none()
    if existing is not None:
        return {"ok": True, "already_attributed": True, "code": existing.referral_code}

    prof = (
        await db.execute(select(ReferralProfile).where(ReferralProfile.code == code))
    ).scalar_one_or_none()
    if prof is None:
        raise HTTPException(404, "Referral code not found.")
    if prof.owner_id == user.id:
        raise HTTPException(400, "You cannot use your own referral code.")

    ev = ReferralEvent(
        referrer_user_id=prof.owner_id,
        referred_user_id=user.id,
        referral_code=code,
        status="signed_up",
        created_at=utcnow(),
    )
    db.add(ev)
    await db.commit()
    return {"ok": True, "attributed": True, "code": code}


@router.post("/campaigns/{campaign_id}/share-report")
async def create_shared_campaign_report(
    campaign_id: int,
    payload: ShareReportBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    camp = (await db.execute(select(Campaign).where(Campaign.id == campaign_id))).scalar_one_or_none()
    ensure_owner(camp, user, "Campaign not found")

    token = secrets.token_urlsafe(18)
    title = (payload.title or "").strip() or f"{camp.name} — Deliverability & Reply Report"
    rep = SharedCampaignReport(
        token=token,
        owner_id=user.id,
        campaign_id=camp.id,
        title=title[:200],
        is_active=True,
        created_at=utcnow(),
    )
    db.add(rep)
    await db.commit()
    return {
        "ok": True,
        "id": rep.id,
        "token": rep.token,
        "title": rep.title,
        "share_url": f"{_APP_URL}/report/{rep.token}",
    }


@router.delete("/share-reports/{report_id}")
async def revoke_shared_campaign_report(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rep = (
        await db.execute(select(SharedCampaignReport).where(SharedCampaignReport.id == report_id))
    ).scalar_one_or_none()
    ensure_owner(rep, user, "Shared report not found")
    rep.is_active = False
    await db.commit()
    return {"ok": True, "revoked": True}


@public_router.get("/reports/{token}")
async def view_public_shared_report(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Public read-only aggregate deliverability report — exposes ZERO lead PII."""
    rep = (
        await db.execute(
            select(SharedCampaignReport).where(
                SharedCampaignReport.token == token,
                SharedCampaignReport.is_active == True,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if rep is None:
        raise HTTPException(404, "Shared report not found or revoked.")

    sent = int(
        (await db.execute(select(func.count(EmailLog.id)).where(EmailLog.campaign_id == rep.campaign_id))).scalar()
        or 0
    )
    human_replies = int(
        (
            await db.execute(
                select(func.count(LeadReply.id)).where(
                    LeadReply.campaign_id == rep.campaign_id,
                    LeadReply.classification == "HUMAN_REPLY",
                )
            )
        ).scalar()
        or 0
    )
    bounces = int(
        (
            await db.execute(
                select(func.count(LeadReply.id)).where(
                    LeadReply.campaign_id == rep.campaign_id,
                    LeadReply.classification.in_(("BOUNCE", "DELIVERY_FAILURE")),
                )
            )
        ).scalar()
        or 0
    )
    ooo_filtered = int(
        (
            await db.execute(
                select(func.count(LeadReply.id)).where(
                    LeadReply.campaign_id == rep.campaign_id,
                    LeadReply.classification.in_(("OUT_OF_OFFICE", "AUTOMATED_REPLY")),
                )
            )
        ).scalar()
        or 0
    )
    reply_rate = round((human_replies / sent) * 100.0, 1) if sent > 0 else 0.0

    prof = (
        await db.execute(select(ReferralProfile).where(ReferralProfile.owner_id == rep.owner_id))
    ).scalar_one_or_none()
    ref_suffix = f"?ref={prof.code}" if prof else "?utm_source=shared_report"

    return {
        "title": rep.title,
        "generated_at": utcnow().isoformat() + "Z",
        "metrics": {
            "emails_sent": sent,
            "genuine_human_replies": human_replies,
            "human_reply_rate_pct": reply_rate,
            "automated_noise_filtered": ooo_filtered,
            "bounces_detected": bounces,
        },
        "attribution": {
            "label": "Deliverability report by sellGym",
            "url": f"{_SITE_URL}/{ref_suffix}",
        },
        "privacy_note": "Aggregate campaign totals only — no recipient names, emails, or message content are exposed.",
    }


@admin_router.get("/overview")
async def admin_referrals_overview(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not (is_super_admin(user) or bool(getattr(user, "is_admin", False))):
        raise HTTPException(403, "Admin access required")
    events = (
        await db.execute(select(ReferralEvent).order_by(desc(ReferralEvent.created_at)).limit(200))
    ).scalars().all()
    partners = (
        await db.execute(select(ReferralProfile).where(ReferralProfile.is_partner == True))  # noqa: E712
    ).scalars().all()
    return {
        "total_events": len(events),
        "partners_count": len(partners),
        "events": [
            {
                "id": e.id,
                "referrer_user_id": e.referrer_user_id,
                "referred_user_id": e.referred_user_id,
                "referral_code": e.referral_code,
                "status": e.status,
                "reward_note": e.reward_note,
                "created_at": e.created_at.isoformat() + "Z" if e.created_at else None,
            }
            for e in events
        ],
    }


@admin_router.post("/{event_id}/grant-reward")
async def admin_grant_referral_reward(
    event_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_user),
):
    """Admin-verified reward grant: extends referrer subscription by +30 days (idempotent)."""
    if not (is_super_admin(admin) or bool(getattr(admin, "is_admin", False))):
        raise HTTPException(403, "Admin access required")
    ev = (await db.execute(select(ReferralEvent).where(ReferralEvent.id == event_id))).scalar_one_or_none()
    if ev is None:
        raise HTTPException(404, "Referral event not found.")
    if ev.status == "rewarded":
        return {"ok": True, "already_rewarded": True}

    referrer = await db.get(User, ev.referrer_user_id)
    if referrer is None:
        raise HTTPException(404, "Referrer user not found.")

    now = utcnow()
    base = referrer.subscription_current_end if (referrer.subscription_current_end and referrer.subscription_current_end > now) else now
    referrer.subscription_current_end = base + dt.timedelta(days=30)
    ev.status = "rewarded"
    ev.reward_note = "+30 days granted after verified paid referral"
    ev.reward_granted_at = now
    await db.commit()
    return {
        "ok": True,
        "event_id": ev.id,
        "referrer_user_id": referrer.id,
        "new_period_end": referrer.subscription_current_end.isoformat() + "Z",
    }


@admin_router.post("/partners/{user_id}")
async def admin_toggle_partner(
    user_id: int,
    payload: PartnerToggleBody,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_user),
):
    if not (is_super_admin(admin) or bool(getattr(admin, "is_admin", False))):
        raise HTTPException(403, "Admin access required")
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found.")
    prof = await get_or_create_referral_profile(db, target)
    prof.is_partner = payload.is_partner
    prof.partner_commission_pct = payload.commission_pct
    await db.commit()
    return {
        "ok": True,
        "user_id": target.id,
        "is_partner": prof.is_partner,
        "partner_commission_pct": prof.partner_commission_pct,
    }
