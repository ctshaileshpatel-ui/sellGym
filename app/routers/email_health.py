"""Email Health Intelligence & Campaign Protection REST API.

All endpoints are strictly tenant-isolated via ``get_current_user`` and
``owner_id == user.id``. Zero fabricated graph data — returns real DB aggregates
and explicit empty states when history is absent.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
from collections import Counter, defaultdict
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.csv_import import CsvImportError, CsvLeadReader, IMPORT_MAX_BYTES
from app.database import get_db
from app.durable_jobs import enqueue_job, kick_durable_worker
from app.email_health.auditor import run_campaign_email_health_audit
from app.email_health.config import (
    catch_all_policy,
    dns_cache_ttl_hours,
    inbox_pause_failure_threshold,
    is_email_health_enabled,
    is_pre_send_enforcement_enabled,
    unknown_policy,
    validation_ttl_hours,
)
from app.email_health.domain_diagnostics import check_sender_domain_diagnostics
from app.email_health.inbox_health import build_campaign_inbox_matrix, build_inboxes_health
from app.email_health.scoring import (
    build_recommendations,
    compute_campaign_health_score,
    compute_inbox_health_score,
    compute_recipient_list_health_score,
)
from app.email_health.validator import (
    CATCH_ALL,
    DISPOSABLE,
    ELIGIBILITY_BLOCKED,
    ELIGIBILITY_ELIGIBLE,
    ELIGIBILITY_RISKY,
    ELIGIBILITY_UNKNOWN,
    HARD_BOUNCED,
    INVALID,
    ROLE_BASED,
    SOFT_BOUNCED,
    SUPPRESSED,
    TEMPORARY_CHECK_FAILURE,
    UNKNOWN,
    UNSUBSCRIBED,
    validate_emails_batch,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailDeliveryEvent,
    EmailHealthAuditJob,
    EmailLog,
    EmailOpen,
    EmailValidationRecord,
    Inbox,
    Lead,
    LeadReply,
    User,
)
from app.time import utcnow

log = logging.getLogger("quickly.routers.email_health")


def _require_enabled() -> None:
    if not is_email_health_enabled():
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(
    prefix="/api/email-health",
    tags=["email-health"],
    dependencies=[Depends(_require_enabled)],
)


def _safe_csv_cell(val: Any) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _serialize_audit_job(job: EmailHealthAuditJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "campaign_id": job.campaign_id,
        "status": job.status,
        "total_prospects": int(job.total_prospects or 0),
        "processed_prospects": int(job.processed_prospects or 0),
        "eligible_count": int(job.eligible_count or 0),
        "risky_count": int(job.risky_count or 0),
        "blocked_count": int(job.blocked_count or 0),
        "unknown_count": int(job.unknown_count or 0),
        "hard_bounced_count": int(job.hard_bounced_count or 0),
        "soft_bounced_count": int(job.soft_bounced_count or 0),
        "suppressed_count": int(job.suppressed_count or 0),
        "unsubscribed_count": int(job.unsubscribed_count or 0),
        "already_contacted_count": int(job.already_contacted_count or 0),
        "duplicate_count": int(job.duplicate_count or 0),
        "temporary_failure_count": int(job.temporary_failure_count or 0),
        "summary": job.summary or {},
        "error_message": job.error_message,
        "started_at": job.started_at.isoformat() + "Z" if job.started_at else None,
        "finished_at": job.finished_at.isoformat() + "Z" if job.finished_at else None,
        "created_at": job.created_at.isoformat() + "Z" if job.created_at else None,
    }


def _serialize_validation_row(r: EmailValidationRecord) -> dict[str, Any]:
    return {
        "id": r.id,
        "email": r.email_normalized,
        "domain": r.domain,
        "status": r.status,
        "send_eligibility": r.send_eligibility,
        "confidence": r.confidence,
        "evidence_source": r.evidence_source,
        "failure_reason": r.failure_reason,
        "syntax_valid": r.syntax_valid,
        "domain_exists": r.domain_exists,
        "mx_valid": r.mx_valid,
        "has_null_mx": bool(r.has_null_mx),
        "mx_records": list(r.mx_records or []),
        "is_disposable": bool(r.is_disposable),
        "is_role_based": bool(r.is_role_based),
        "is_catch_all": bool(r.is_catch_all),
        "is_published_evidence": bool(r.is_published_evidence),
        "is_suppressed": bool(r.is_suppressed),
        "is_unsubscribed": bool(r.is_unsubscribed),
        "historical_hard_bounces": int(r.historical_hard_bounces or 0),
        "historical_soft_bounces": int(r.historical_soft_bounces or 0),
        "historical_sends": int(r.historical_sends or 0),
        "last_bounce_at": r.last_bounce_at.isoformat() + "Z" if r.last_bounce_at else None,
        "last_send_at": r.last_send_at.isoformat() + "Z" if r.last_send_at else None,
        "last_validated_at": r.last_validated_at.isoformat() + "Z" if r.last_validated_at else None,
    }


class ValidateBatchPayload(BaseModel):
    emails: list[str] = Field(..., min_length=1, max_length=200)
    persist: bool = True
    skip_dns: bool = False


class AuditStartPayload(BaseModel):
    batch_size: int = Field(default=100, ge=10, le=500)
    run_sync: bool = False
    skip_dns: bool = False


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@router.get("/config")
async def get_email_health_config(user: User = Depends(get_current_user)):
    return {
        "enabled": is_email_health_enabled(),
        "pre_send_enforcement_enabled": is_pre_send_enforcement_enabled(),
        "catch_all_policy": catch_all_policy(),
        "unknown_policy": unknown_policy(),
        "validation_ttl_hours": validation_ttl_hours(),
        "dns_cache_ttl_hours": dns_cache_ttl_hours(),
        "inbox_pause_failure_threshold": inbox_pause_failure_threshold(),
        "mode_label": "Enforcing" if is_pre_send_enforcement_enabled() else "Read-Only Audit + Compliance Gate",
    }


# ---------------------------------------------------------------------------
# Overview & 8 Real-Data Analytics Charts
# ---------------------------------------------------------------------------

@router.get("/overview")
async def get_email_health_overview(
    days: int = Query(default=30, ge=1, le=365),
    campaign_id: Optional[int] = None,
    inbox_id: Optional[int] = None,
    domain: Optional[str] = None,
    status: Optional[str] = None,
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    now = utcnow()
    since = now - dt.timedelta(days=days)
    dom_norm = (domain or "").strip().lower() or None
    status_norm = (status or "").strip().upper() or None

    # Validate ownership of filter IDs if supplied
    if campaign_id is not None:
        camp_chk = await db.scalar(select(Campaign.id).where(Campaign.id == campaign_id, Campaign.owner_id == user.id))
        if camp_chk is None:
            raise HTTPException(404, "Campaign not found")
    if inbox_id is not None:
        inb_chk = await db.scalar(select(Inbox.id).where(Inbox.id == inbox_id, Inbox.owner_id == user.id))
        if inb_chk is None:
            raise HTTPException(404, "Inbox not found")

    # 1. Recipient validation counts from email_validation_record (+ fallback Lead totals)
    val_stmt = select(EmailValidationRecord).where(EmailValidationRecord.owner_id == user.id)
    if dom_norm:
        val_stmt = val_stmt.where(EmailValidationRecord.domain == dom_norm)
    if status_norm:
        val_stmt = val_stmt.where(EmailValidationRecord.status == status_norm)
    if campaign_id is not None:
        camp_emails = (
            await db.execute(
                select(func.lower(Lead.email))
                .join(CampaignLead, CampaignLead.lead_id == Lead.id)
                .where(CampaignLead.campaign_id == campaign_id, Lead.owner_id == user.id)
            )
        ).scalars().all()
        if not camp_emails:
            val_records: list[EmailValidationRecord] = []
        else:
            val_records = (
                await db.execute(val_stmt.where(EmailValidationRecord.email_normalized.in_(list(set(camp_emails)))))
            ).scalars().all()
    else:
        val_records = (await db.execute(val_stmt)).scalars().all()

    total_leads = int(
        await db.scalar(select(func.count(Lead.id)).where(Lead.owner_id == user.id)) or 0
    )
    unsub_leads = int(
        await db.scalar(select(func.count(Lead.id)).where(Lead.owner_id == user.id, Lead.status == "unsubscribed")) or 0
    )
    bounced_leads = int(
        await db.scalar(select(func.count(Lead.id)).where(Lead.owner_id == user.id, Lead.status == "bounced")) or 0
    )
    dup_leads_count = 0
    dup_rows = (
        await db.execute(
            select(func.lower(Lead.email), func.count(Lead.id))
            .where(Lead.owner_id == user.id)
            .group_by(func.lower(Lead.email))
            .having(func.count(Lead.id) > 1)
        )
    ).all()
    dup_leads_count = sum(int(c - 1) for _, c in dup_rows)

    rec_counts = {
        "total": len(val_records),
        "total_contacts_in_db": total_leads,
        "eligible": sum(1 for r in val_records if r.send_eligibility == ELIGIBILITY_ELIGIBLE),
        "risky": sum(1 for r in val_records if r.send_eligibility == ELIGIBILITY_RISKY),
        "blocked": sum(1 for r in val_records if r.send_eligibility == ELIGIBILITY_BLOCKED),
        "unknown": sum(1 for r in val_records if r.send_eligibility == ELIGIBILITY_UNKNOWN),
        "hard_bounced": max(bounced_leads, sum(1 for r in val_records if r.status == HARD_BOUNCED)),
        "soft_bounced": sum(1 for r in val_records if r.status == SOFT_BOUNCED),
        "suppressed": sum(1 for r in val_records if r.status == SUPPRESSED),
        "unsubscribed": max(unsub_leads, sum(1 for r in val_records if r.status == UNSUBSCRIBED)),
        "invalid": sum(1 for r in val_records if r.status == INVALID),
        "catch_all": sum(1 for r in val_records if r.status == CATCH_ALL),
        "disposable": sum(1 for r in val_records if r.status == DISPOSABLE),
        "role_based": sum(1 for r in val_records if r.status == ROLE_BASED),
        "temporary_failure": sum(1 for r in val_records if r.status == TEMPORARY_CHECK_FAILURE),
        "duplicates": dup_leads_count,
    }

    # Chart 1: Overall recipient health distribution
    status_counter = Counter(r.status for r in val_records)
    recipient_distribution = [
        {"status": st, "count": cnt}
        for st, cnt in status_counter.most_common()
    ]

    # Chart 8: Recipient validation trends (by day)
    val_daily: dict[str, dict[str, int]] = defaultdict(lambda: {"eligible": 0, "risky": 0, "blocked": 0, "unknown": 0})
    for r in val_records:
        if r.last_validated_at and r.last_validated_at >= since:
            dk = r.last_validated_at.strftime("%Y-%m-%d")
            bucket = r.send_eligibility if r.send_eligibility in ("eligible", "risky", "blocked", "unknown") else "unknown"
            val_daily[dk][bucket] += 1
    validation_trends = [
        {"date": d, **vals} for d, vals in sorted(val_daily.items())
    ]

    # 2. EmailLog + EmailDeliveryEvent daily delivery trends (Charts 2, 3, 6, 7)
    log_stmt = (
        select(EmailLog.sent_at, EmailLog.campaign_id, EmailLog.inbox_id)
        .join(Campaign, Campaign.id == EmailLog.campaign_id)
        .where(Campaign.owner_id == user.id, EmailLog.sent_at >= since)
    )
    if campaign_id is not None:
        log_stmt = log_stmt.where(EmailLog.campaign_id == campaign_id)
    if inbox_id is not None:
        log_stmt = log_stmt.where(EmailLog.inbox_id == inbox_id)
    if dom_norm:
        log_stmt = log_stmt.join(Lead, Lead.id == EmailLog.lead_id).where(func.lower(Lead.email).endswith(f"@{dom_norm}"))
    sent_rows = (await db.execute(log_stmt)).all()

    ev_stmt = select(EmailDeliveryEvent).where(
        EmailDeliveryEvent.owner_id == user.id,
        EmailDeliveryEvent.occurred_at >= since,
    )
    if campaign_id is not None:
        ev_stmt = ev_stmt.where(EmailDeliveryEvent.campaign_id == campaign_id)
    if inbox_id is not None:
        ev_stmt = ev_stmt.where(EmailDeliveryEvent.inbox_id == inbox_id)
    if dom_norm:
        ev_stmt = ev_stmt.where(func.lower(EmailDeliveryEvent.recipient_email).endswith(f"@{dom_norm}"))
    events = (await db.execute(ev_stmt)).scalars().all()

    daily_activity: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"sent": 0, "failures": 0, "bounces": 0, "temp_failures": 0}
    )
    for sent_at, _cid, _iid in sent_rows:
        if sent_at:
            daily_activity[sent_at.strftime("%Y-%m-%d")]["sent"] += 1

    failure_reasons_counter: Counter[str] = Counter()
    for ev in events:
        if not ev.occurred_at:
            continue
        dk = ev.occurred_at.strftime("%Y-%m-%d")
        if ev.event_type in ("hard_bounce", "permanent_failure", "mail_blocked"):
            daily_activity[dk]["failures"] += 1
            daily_activity[dk]["bounces"] += 1
            failure_reasons_counter[ev.error_code or ev.event_type] += 1
        elif ev.event_type in ("temporary_failure", "rate_limited", "quota_exceeded", "auth_failure", "soft_bounce"):
            daily_activity[dk]["failures"] += 1
            daily_activity[dk]["temp_failures"] += 1
            failure_reasons_counter[ev.error_code or ev.event_type] += 1

    # Also incorporate historical bounce replies by day
    rep_b_stmt = (
        select(LeadReply.replied_at, LeadReply.classification, LeadReply.campaign_id)
        .join(Campaign, Campaign.id == LeadReply.campaign_id)
        .where(
            Campaign.owner_id == user.id,
            LeadReply.replied_at >= since,
            LeadReply.classification.in_(("BOUNCE", "MAIL_BLOCKED", "DELIVERY_FAILURE")),
        )
    )
    if campaign_id is not None:
        rep_b_stmt = rep_b_stmt.where(LeadReply.campaign_id == campaign_id)
    rep_b_rows = (await db.execute(rep_b_stmt)).all()
    for rep_at, cls_val, _cid in rep_b_rows:
        if rep_at:
            dk = rep_at.strftime("%Y-%m-%d")
            if cls_val in ("BOUNCE", "MAIL_BLOCKED"):
                daily_activity[dk]["bounces"] += 1
                failure_reasons_counter[cls_val] += 1
            else:
                daily_activity[dk]["temp_failures"] += 1
                failure_reasons_counter["DELIVERY_FAILURE"] += 1

    delivery_trends = [
        {
            "date": d,
            "sent": v["sent"],
            "failures": v["failures"],
            "bounces": v["bounces"],
            "temp_failures": v["temp_failures"],
            "bounce_rate_pct": round((v["bounces"] / v["sent"] * 100.0), 2) if v["sent"] > 0 else 0.0,
        }
        for d, v in sorted(daily_activity.items())
    ]

    failure_reasons = [
        {"reason": k, "count": v} for k, v in failure_reasons_counter.most_common(10)
    ]

    # 3. Sender inboxes health (Chart 4)
    inboxes = await build_inboxes_health(
        db, user.id, days=days, campaign_id=campaign_id, inbox_id=inbox_id, skip_dns=skip_dns
    )
    inbox_counts = {
        "total": len(inboxes),
        "healthy": sum(1 for i in inboxes if i["status"] == "HEALTHY"),
        "warning": sum(1 for i in inboxes if i["status"] == "WARNING"),
        "critical": sum(1 for i in inboxes if i["status"] in ("CRITICAL", "DISCONNECTED")),
        "unknown": sum(1 for i in inboxes if i["status"] == "UNKNOWN"),
    }
    inbox_performance = [
        {
            "inbox_id": i["id"],
            "email": i["email"],
            "provider": i["provider"],
            "sent": i["sending"]["api_accepted_sends"],
            "failures": i["sending"]["permanent_failures"] + i["sending"]["temporary_failures"],
            "bounces": i["sending"]["bounce_events"],
            "health_score": i["health_score"],
            "status": i["status"],
        }
        for i in inboxes
    ]

    # 4. Campaign-wise email health (Chart 5)
    camp_stmt = select(Campaign).where(Campaign.owner_id == user.id)
    if campaign_id is not None:
        camp_stmt = camp_stmt.where(Campaign.id == campaign_id)
    campaigns = (await db.execute(camp_stmt.order_by(Campaign.id.desc()).limit(50))).scalars().all()
    campaign_health_rows: list[dict[str, Any]] = []

    if campaigns:
        cids = [c.id for c in campaigns]
        cl_counts = dict(
            (
                await db.execute(
                    select(CampaignLead.campaign_id, func.count(CampaignLead.id))
                    .where(CampaignLead.campaign_id.in_(cids))
                    .group_by(CampaignLead.campaign_id)
                )
            ).all()
        )
        sent_counts = dict(
            (
                await db.execute(
                    select(EmailLog.campaign_id, func.count(EmailLog.id))
                    .where(EmailLog.campaign_id.in_(cids), EmailLog.sent_at >= since)
                    .group_by(EmailLog.campaign_id)
                )
            ).all()
        )
        b_counts = dict(
            (
                await db.execute(
                    select(CampaignLead.campaign_id, func.count(CampaignLead.id))
                    .where(
                        CampaignLead.campaign_id.in_(cids),
                        CampaignLead.enrollment_status == "bounced",
                    )
                    .group_by(CampaignLead.campaign_id)
                )
            ).all()
        )
        hr_counts = dict(
            (
                await db.execute(
                    select(LeadReply.campaign_id, func.count(LeadReply.id))
                    .where(
                        LeadReply.campaign_id.in_(cids),
                        LeadReply.replied_at >= since,
                        LeadReply.classification == "HUMAN_REPLY",
                    )
                    .group_by(LeadReply.campaign_id)
                )
            ).all()
        )
        for c in campaigns:
            tot_p = int(cl_counts.get(c.id, 0))
            snt = int(sent_counts.get(c.id, 0))
            bnc = int(b_counts.get(c.id, 0))
            b_rate = round((bnc / snt * 100.0), 1) if snt > 0 else 0.0
            campaign_health_rows.append({
                "campaign_id": c.id,
                "campaign_name": c.name,
                "status": c.status,
                "total_prospects": tot_p,
                "sent": snt,
                "hard_bounced": bnc,
                "human_replies": int(hr_counts.get(c.id, 0)),
                "bounce_rate_pct": b_rate,
            })

    # 5. Campaign-to-inbox mapping table
    campaign_inbox_matrix = await build_campaign_inbox_matrix(db, user.id, days=days, campaign_id=campaign_id)

    # 6. Deterministic explainable scores
    rec_score = compute_recipient_list_health_score(rec_counts)
    inb_score = compute_inbox_health_score(inboxes)
    worst_inb = (
        "CRITICAL" if inbox_counts["critical"] > 0
        else ("WARNING" if inbox_counts["warning"] > 0 else "HEALTHY" if inbox_counts["healthy"] > 0 else "UNKNOWN")
    )
    total_sent_period = sum(d["sent"] for d in delivery_trends)
    total_bounces_period = sum(d["bounces"] for d in delivery_trends)
    overall_bounce_rate = round((total_bounces_period / total_sent_period * 100.0), 2) if total_sent_period > 0 else 0.0
    camp_score = compute_campaign_health_score(
        recipient_score=rec_score,
        inbox_health_status=worst_inb,
        bounce_rate_pct=overall_bounce_rate,
        total_sent=total_sent_period,
    )

    recommendations = build_recommendations(
        recipient_counts=rec_counts,
        inboxes=inboxes,
        campaigns=campaign_health_rows,
    )

    # 7. Open tracking accuracy summary
    open_summary = await _compute_open_tracking_summary(db, user.id, since=since, campaign_id=campaign_id, inbox_id=inbox_id)

    await db.commit()
    return {
        "window_days": days,
        "config": {
            "pre_send_enforcement_enabled": is_pre_send_enforcement_enabled(),
            "catch_all_policy": catch_all_policy(),
            "unknown_policy": unknown_policy(),
        },
        "recipient_counts": rec_counts,
        "inbox_counts": inbox_counts,
        "scores": {
            "recipient_list": rec_score,
            "sender_inboxes": inb_score,
            "campaign_health": camp_score,
        },
        "charts": {
            "recipient_distribution": recipient_distribution,
            "delivery_trends": delivery_trends,
            "bounce_rate_history": [{"date": d["date"], "bounce_rate_pct": d["bounce_rate_pct"], "bounces": d["bounces"]} for d in delivery_trends],
            "inbox_performance": inbox_performance,
            "campaign_health": campaign_health_rows,
            "daily_sending_activity": [{"date": d["date"], "sent": d["sent"], "failures": d["failures"]} for d in delivery_trends],
            "failure_reasons": failure_reasons,
            "validation_trends": validation_trends,
        },
        "inboxes": inboxes,
        "campaign_inbox_matrix": campaign_inbox_matrix,
        "open_tracking": open_summary,
        "recommendations": recommendations,
    }


async def _compute_open_tracking_summary(
    db: AsyncSession,
    owner_id: int,
    *,
    since: dt.datetime,
    campaign_id: Optional[int] = None,
    inbox_id: Optional[int] = None,
) -> dict[str, Any]:
    stmt = (
        select(EmailOpen.classification, EmailOpen.is_unique, func.count(EmailOpen.id))
        .join(EmailLog, EmailLog.id == EmailOpen.email_log_id)
        .join(Campaign, Campaign.id == EmailLog.campaign_id)
        .where(Campaign.owner_id == owner_id, EmailOpen.opened_at >= since)
    )
    if campaign_id is not None:
        stmt = stmt.where(EmailLog.campaign_id == campaign_id)
    if inbox_id is not None:
        stmt = stmt.where(EmailLog.inbox_id == inbox_id)
    rows = (await db.execute(stmt.group_by(EmailOpen.classification, EmailOpen.is_unique))).all()

    raw_total = 0
    unique_total = 0
    human_likely = 0
    automated_proxy = 0
    unknown = 0
    for cls_val, is_uniq, cnt in rows:
        c = int(cnt or 0)
        raw_total += c
        if is_uniq:
            unique_total += c
        if cls_val == "HUMAN_LIKELY":
            human_likely += c
        elif cls_val == "AUTOMATED_OR_PROXY":
            automated_proxy += c
        else:
            unknown += c

    return {
        "raw_opens": raw_total,
        "filtered_human_likely_opens": human_likely,
        "suspected_automated_or_proxy": automated_proxy,
        "unknown_opens": unknown,
        "unique_tracked_opens": unique_total,
        "limitations": (
            "Apple Mail Privacy Protection (MPP), Google Image Proxy, Yahoo Proxy, and corporate security scanners "
            "can pre-fetch tracking pixels or mask recipient User-Agents. Open metrics are never sole proof of human reading."
        ),
    }


# ---------------------------------------------------------------------------
# Recipient Validation Explorer & Ad-hoc Batch Validation
# ---------------------------------------------------------------------------

@router.get("/recipients")
async def list_validated_recipients(
    q: Optional[str] = None,
    status: Optional[str] = None,
    eligibility: Optional[str] = None,
    domain: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(EmailValidationRecord).where(EmailValidationRecord.owner_id == user.id)
    if status:
        stmt = stmt.where(EmailValidationRecord.status == status.strip().upper())
    if eligibility:
        stmt = stmt.where(EmailValidationRecord.send_eligibility == eligibility.strip().lower())
    if domain:
        stmt = stmt.where(EmailValidationRecord.domain == domain.strip().lower())
    if q:
        q_like = f"%{q.strip().lower()}%"
        stmt = stmt.where(EmailValidationRecord.email_normalized.like(q_like))

    total = int(
        await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    )
    rows = (
        await db.execute(
            stmt.order_by(EmailValidationRecord.last_validated_at.desc(), EmailValidationRecord.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    return {
        "total": total,
        "items": [_serialize_validation_row(r) for r in rows],
    }


@router.post("/validate")
async def validate_emails_endpoint(
    payload: ValidateBatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    results = await validate_emails_batch(
        payload.emails,
        db=db,
        owner_id=user.id,
        skip_dns=payload.skip_dns,
        persist=payload.persist,
    )
    await db.commit()
    return {"results": [r.to_dict() for r in results]}


# ---------------------------------------------------------------------------
# New CSV Upload Validation Preview & Downloadable Report
# ---------------------------------------------------------------------------

async def _run_csv_health_analysis(
    file: UploadFile,
    db: AsyncSession,
    owner_id: int,
    *,
    skip_dns: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw = await file.read(IMPORT_MAX_BYTES + 1)
    if len(raw) > IMPORT_MAX_BYTES:
        raise HTTPException(413, "CSV exceeds maximum upload size (25 MB)")
    try:
        text_content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text_content = raw.decode("latin-1", errors="replace")

    try:
        reader = CsvLeadReader(io.StringIO(text_content))
        parsed_rows = list(reader.rows())
    except CsvImportError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not parsed_rows:
        raise HTTPException(400, "CSV contains no data rows")

    emails = [em for _rn, em, _n, _cd, _cells in parsed_rows]
    # Check existing contacts before validation for duplicate/existing reporting
    results = await validate_emails_batch(
        emails,
        db=db,
        owner_id=owner_id,
        skip_dns=skip_dns,
        persist=True,
    )
    await db.commit()

    # Track summary counts
    counts = {
        "total_uploaded": len(results),
        "eligible": 0,
        "risky": 0,
        "invalid": 0,
        "previously_bounced": 0,
        "suppressed": 0,
        "unsubscribed": 0,
        "catch_all": 0,
        "disposable": 0,
        "role_based": 0,
        "duplicate": 0,
        "unknown": 0,
        "temporary_failures": 0,
    }
    detailed: list[dict[str, Any]] = []

    for (row_num, _raw_em, name, custom_data, _cells), vr in zip(parsed_rows, results):
        if vr.is_duplicate:
            counts["duplicate"] += 1
        elif vr.send_eligibility == ELIGIBILITY_ELIGIBLE:
            counts["eligible"] += 1
        elif vr.send_eligibility == ELIGIBILITY_RISKY:
            counts["risky"] += 1
        elif vr.send_eligibility == ELIGIBILITY_UNKNOWN:
            counts["unknown"] += 1

        if vr.status == INVALID:
            counts["invalid"] += 1
        elif vr.status == HARD_BOUNCED:
            counts["previously_bounced"] += 1
        elif vr.status == SUPPRESSED:
            counts["suppressed"] += 1
        elif vr.status == UNSUBSCRIBED:
            counts["unsubscribed"] += 1
        elif vr.status == CATCH_ALL:
            counts["catch_all"] += 1
        elif vr.status == DISPOSABLE:
            counts["disposable"] += 1
        elif vr.status == ROLE_BASED:
            counts["role_based"] += 1
        elif vr.status == TEMPORARY_CHECK_FAILURE:
            counts["temporary_failures"] += 1

        detailed.append({
            "row_number": row_num,
            "name": name,
            "email": vr.email,
            "domain": vr.domain,
            "status": "DUPLICATE" if vr.is_duplicate else vr.status,
            "send_eligibility": "blocked" if vr.is_duplicate else vr.send_eligibility,
            "confidence": vr.confidence,
            "evidence_source": vr.evidence_source,
            "failure_reason": "Duplicate email within uploaded CSV" if vr.is_duplicate else vr.failure_reason,
            "mx_records": ", ".join(vr.mx_records),
            "historical_hard_bounces": vr.historical_hard_bounces,
            "is_suppressed": vr.is_suppressed,
            "is_unsubscribed": vr.is_unsubscribed,
            "custom_data": custom_data,
        })

    flagged = [r for r in detailed if r["send_eligibility"] != ELIGIBILITY_ELIGIBLE]
    summary = {
        "counts": counts,
        "flagged_preview": flagged[:200],
        "total_flagged": len(flagged),
        "note": (
            "Invalid, hard-bounced, suppressed, and unsubscribed recipients are blocked from sendable import queues. "
            "Temporary DNS failures are not marked permanently invalid."
        ),
    }
    return summary, detailed


@router.post("/csv/preview")
async def preview_csv_email_health(
    file: UploadFile = File(...),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    summary, _detailed = await _run_csv_health_analysis(file, db, user.id, skip_dns=skip_dns)
    return summary


@router.post("/csv/report")
async def download_csv_email_health_report(
    file: UploadFile = File(...),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    _summary, detailed = await _run_csv_health_analysis(file, db, user.id, skip_dns=skip_dns)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "row_number",
        "email",
        "name",
        "domain",
        "validation_status",
        "send_eligibility",
        "confidence",
        "evidence_source",
        "reason",
        "mx_records",
        "historical_hard_bounces",
        "is_suppressed",
        "is_unsubscribed",
    ])
    for r in detailed:
        writer.writerow([
            _safe_csv_cell(r["row_number"]),
            _safe_csv_cell(r["email"]),
            _safe_csv_cell(r["name"]),
            _safe_csv_cell(r["domain"]),
            _safe_csv_cell(r["status"]),
            _safe_csv_cell(r["send_eligibility"]),
            _safe_csv_cell(r["confidence"]),
            _safe_csv_cell(r["evidence_source"]),
            _safe_csv_cell(r["failure_reason"]),
            _safe_csv_cell(r["mx_records"]),
            _safe_csv_cell(r["historical_hard_bounces"]),
            _safe_csv_cell(r["is_suppressed"]),
            _safe_csv_cell(r["is_unsubscribed"]),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sellgym-email-health-report.csv"'},
    )


# ---------------------------------------------------------------------------
# Connected Sender Inbox Health & Domain Diagnostics
# ---------------------------------------------------------------------------

@router.get("/inboxes")
async def list_inboxes_health(
    days: int = Query(default=30, ge=1, le=365),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    items = await build_inboxes_health(db, user.id, days=days, skip_dns=skip_dns)
    await db.commit()
    return {"items": items, "total": len(items)}


@router.get("/inboxes/{inbox_id}")
async def get_inbox_health_detail(
    inbox_id: int,
    days: int = Query(default=30, ge=1, le=365),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    items = await build_inboxes_health(db, user.id, days=days, inbox_id=inbox_id, skip_dns=skip_dns)
    if not items:
        raise HTTPException(404, "Inbox not found")

    since = utcnow() - dt.timedelta(days=days)
    recent_events = (
        await db.execute(
            select(EmailDeliveryEvent)
            .where(
                EmailDeliveryEvent.owner_id == user.id,
                EmailDeliveryEvent.inbox_id == inbox_id,
                EmailDeliveryEvent.occurred_at >= since,
            )
            .order_by(EmailDeliveryEvent.occurred_at.desc())
            .limit(100)
        )
    ).scalars().all()
    await db.commit()
    return {
        "inbox": items[0],
        "recent_events": [
            {
                "id": e.id,
                "campaign_id": e.campaign_id,
                "lead_id": e.lead_id,
                "recipient_email": e.recipient_email,
                "event_type": e.event_type,
                "error_code": e.error_code,
                "reason": e.reason,
                "is_permanent": bool(e.is_permanent),
                "source": e.source,
                "occurred_at": e.occurred_at.isoformat() + "Z" if e.occurred_at else None,
            }
            for e in recent_events
        ],
    }


@router.post("/inboxes/{inbox_id}/check-domain")
async def refresh_inbox_domain_diagnostics(
    inbox_id: int,
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    inb = (
        await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.owner_id == user.id))
    ).scalar_one_or_none()
    if inb is None:
        raise HTTPException(404, "Inbox not found")
    diag = await check_sender_domain_diagnostics(inb.email, db=db, force_refresh=True, skip_dns=skip_dns)
    await db.commit()
    return diag


# ---------------------------------------------------------------------------
# Existing Campaign Email Health Panel & Resumable Audit
# ---------------------------------------------------------------------------

@router.get("/campaigns/{campaign_id}")
async def get_campaign_email_health(
    campaign_id: int,
    days: int = Query(default=30, ge=1, le=365),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    ensure_owner(campaign, user, "Campaign not found")

    cl_rows = (
        await db.execute(
            select(CampaignLead, Lead)
            .join(Lead, Lead.id == CampaignLead.lead_id)
            .where(CampaignLead.campaign_id == campaign.id)
        )
    ).all()
    total_prospects = len(cl_rows)
    emails = [((lead.email or "").strip().lower()) for _cl, lead in cl_rows if lead.email]
    email_set = list(set(emails))

    val_map: dict[str, EmailValidationRecord] = {}
    if email_set:
        vrows = (
            await db.execute(
                select(EmailValidationRecord).where(
                    EmailValidationRecord.owner_id == user.id,
                    EmailValidationRecord.email_normalized.in_(email_set),
                )
            )
        ).scalars().all()
        val_map = {r.email_normalized: r for r in vrows}

    contacted_ids = set(
        (
            await db.execute(
                select(EmailLog.lead_id).where(EmailLog.campaign_id == campaign.id).distinct()
            )
        ).scalars().all()
    )

    counts = {
        "total": total_prospects,
        "eligible": 0,
        "risky": 0,
        "blocked": 0,
        "unknown": 0,
        "pending_validation": 0,
        "already_contacted": 0,
        "hard_bounced": 0,
        "suppressed": 0,
        "unsubscribed": 0,
    }
    flagged_prospects: list[dict[str, Any]] = []

    for cl, lead in cl_rows:
        em = (lead.email or "").strip().lower()
        if lead.id in contacted_ids:
            counts["already_contacted"] += 1
        vr = val_map.get(em)
        if vr is None:
            if cl.enrollment_status == "bounced" or lead.status == "bounced":
                counts["blocked"] += 1
                counts["hard_bounced"] += 1
                flagged_prospects.append({
                    "lead_id": lead.id, "email": em, "name": lead.name,
                    "status": HARD_BOUNCED, "send_eligibility": ELIGIBILITY_BLOCKED,
                    "reason": "Historical bounced status",
                })
            elif cl.enrollment_status == "unsubscribed" or lead.status == "unsubscribed":
                counts["blocked"] += 1
                counts["unsubscribed"] += 1
                flagged_prospects.append({
                    "lead_id": lead.id, "email": em, "name": lead.name,
                    "status": UNSUBSCRIBED, "send_eligibility": ELIGIBILITY_BLOCKED,
                    "reason": "Historical unsubscribed status",
                })
            else:
                counts["pending_validation"] += 1
                counts["unknown"] += 1
            continue

        if vr.send_eligibility == ELIGIBILITY_ELIGIBLE:
            counts["eligible"] += 1
        elif vr.send_eligibility == ELIGIBILITY_RISKY:
            counts["risky"] += 1
        elif vr.send_eligibility == ELIGIBILITY_BLOCKED:
            counts["blocked"] += 1
        else:
            counts["unknown"] += 1

        if vr.status == HARD_BOUNCED:
            counts["hard_bounced"] += 1
        elif vr.status == SUPPRESSED:
            counts["suppressed"] += 1
        elif vr.status == UNSUBSCRIBED:
            counts["unsubscribed"] += 1

        if vr.send_eligibility != ELIGIBILITY_ELIGIBLE and len(flagged_prospects) < 200:
            flagged_prospects.append({
                "lead_id": lead.id,
                "email": em,
                "name": lead.name,
                "status": vr.status,
                "send_eligibility": vr.send_eligibility,
                "confidence": vr.confidence,
                "reason": vr.failure_reason,
                "evidence_source": vr.evidence_source,
            })

    latest_audit = (
        await db.execute(
            select(EmailHealthAuditJob)
            .where(EmailHealthAuditJob.owner_id == user.id, EmailHealthAuditJob.campaign_id == campaign.id)
            .order_by(EmailHealthAuditJob.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    inbox_matrix = await build_campaign_inbox_matrix(db, user.id, days=days, campaign_id=campaign.id)
    sent_total = sum(r["sends"] for r in inbox_matrix)
    fail_total = sum(r["failures"] for r in inbox_matrix)
    b_rate = round((fail_total / sent_total * 100.0), 1) if sent_total > 0 else 0.0
    rec_score = compute_recipient_list_health_score(counts)
    camp_score = compute_campaign_health_score(
        recipient_score=rec_score,
        bounce_rate_pct=b_rate,
        total_sent=sent_total,
    )

    return {
        "campaign_id": campaign.id,
        "campaign_name": campaign.name,
        "campaign_status": campaign.status,
        "approval_status": campaign.approval_status,
        "counts": counts,
        "health_score": camp_score,
        "inbox_performance": inbox_matrix,
        "flagged_prospects": flagged_prospects,
        "latest_audit": _serialize_audit_job(latest_audit) if latest_audit else None,
        "pre_send_enforcement_enabled": is_pre_send_enforcement_enabled(),
    }


@router.post("/campaigns/{campaign_id}/audit", status_code=201)
async def start_campaign_email_health_audit(
    campaign_id: int,
    payload: AuditStartPayload,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    ensure_owner(campaign, user, "Campaign not found")

    total = int(
        await db.scalar(
            select(func.count(CampaignLead.id)).where(CampaignLead.campaign_id == campaign.id)
        )
        or 0
    )
    job = EmailHealthAuditJob(
        owner_id=user.id,
        campaign_id=campaign.id,
        status="queued",
        total_prospects=total,
    )
    db.add(job)
    await db.flush()

    if payload.run_sync:
        await db.commit()
        finished = await run_campaign_email_health_audit(
            db, job.id, batch_size=payload.batch_size, skip_dns=payload.skip_dns
        )
        return _serialize_audit_job(finished)

    bg = await enqueue_job(
        db,
        "email_health_audit",
        {
            "audit_job_id": job.id,
            "batch_size": payload.batch_size,
            "skip_dns": payload.skip_dns,
        },
        dedupe_key=f"email_health_audit:{campaign.id}",
    )
    if bg is not None:
        job.background_job_id = bg.id
    await db.commit()
    kick_durable_worker(background_tasks)
    return _serialize_audit_job(job)


@router.post("/campaigns/{campaign_id}/audits/{job_id}/cancel")
async def cancel_campaign_email_health_audit(
    campaign_id: int,
    job_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = (
        await db.execute(
            select(EmailHealthAuditJob).where(
                EmailHealthAuditJob.id == job_id,
                EmailHealthAuditJob.campaign_id == campaign_id,
                EmailHealthAuditJob.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(404, "Audit job not found")
    if job.status in ("completed", "failed"):
        return _serialize_audit_job(job)
    job.status = "cancelled"
    job.finished_at = utcnow()
    await db.commit()
    return _serialize_audit_job(job)


# ---------------------------------------------------------------------------
# Open Tracking Accuracy & Recommendations
# ---------------------------------------------------------------------------

@router.get("/open-tracking")
async def get_open_tracking_accuracy(
    days: int = Query(default=30, ge=1, le=365),
    campaign_id: Optional[int] = None,
    inbox_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    since = utcnow() - dt.timedelta(days=days)
    return await _compute_open_tracking_summary(db, user.id, since=since, campaign_id=campaign_id, inbox_id=inbox_id)


@router.get("/recommendations")
async def get_recommendations(
    days: int = Query(default=30, ge=1, le=365),
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    overview = await get_email_health_overview(days=days, skip_dns=skip_dns, db=db, user=user)
    return {"items": overview["recommendations"]}


# ---------------------------------------------------------------------------
# Prompt 1: Pre-Flight Launch Gate & Per-Inbox Circuit Breaker
# ---------------------------------------------------------------------------

@router.get("/campaigns/{campaign_id}/preflight")
async def get_campaign_preflight(
    campaign_id: int,
    skip_dns: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.email_health.preflight import run_campaign_preflight

    camp = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id, Campaign.owner_id == user.id))
    ).scalar_one_or_none()
    if camp is None:
        raise HTTPException(404, "Campaign not found")
    return await run_campaign_preflight(db, camp, skip_dns=skip_dns)


@router.get("/inboxes/{inbox_id}/circuit-breaker")
async def get_inbox_circuit_breaker_status(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.email_health.circuit_breaker import evaluate_inbox_circuit_breaker
    from app.models import CircuitBreakerEvent

    inb = (
        await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.owner_id == user.id))
    ).scalar_one_or_none()
    if inb is None:
        raise HTTPException(404, "Inbox not found")
    status = await evaluate_inbox_circuit_breaker(db, inb, apply_action=False)
    events = (
        await db.execute(
            select(CircuitBreakerEvent)
            .where(CircuitBreakerEvent.owner_id == user.id, CircuitBreakerEvent.inbox_id == inbox_id)
            .order_by(CircuitBreakerEvent.created_at.desc())
            .limit(20)
        )
    ).scalars().all()
    status["history"] = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "reason": e.reason,
            "hard_bounces": e.hard_bounces,
            "sample_size": e.sample_size,
            "limit_errors_60m": e.limit_errors_60m,
            "created_at": e.created_at.isoformat() + "Z" if e.created_at else None,
        }
        for e in events
    ]
    return status


class BreakerResumePayload(BaseModel):
    note: Optional[str] = None


@router.post("/inboxes/{inbox_id}/resume-breaker")
async def resume_inbox_circuit_breaker(
    inbox_id: int,
    payload: BreakerResumePayload = BreakerResumePayload(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.email_health.circuit_breaker import resume_inbox_breaker_manual

    inb = (
        await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.owner_id == user.id))
    ).scalar_one_or_none()
    if inb is None:
        raise HTTPException(404, "Inbox not found")
    ev = await resume_inbox_breaker_manual(db, inbox=inb, actor_user_id=user.id, note=payload.note or "")
    await db.commit()
    return {"ok": True, "inbox_id": inb.id, "paused": False, "audit_event_id": ev.id}
