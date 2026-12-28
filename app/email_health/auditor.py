"""Resumable, checkpointed Email Health Audit for existing campaigns.

Strictly read-only with respect to campaign sending state:
- NEVER deletes historical campaign records
- NEVER resets analytics
- NEVER resends previously sent emails
- NEVER cancels an entire campaign
- NEVER activates a campaign
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_health.validator import (
    ELIGIBILITY_BLOCKED,
    ELIGIBILITY_ELIGIBLE,
    ELIGIBILITY_RISKY,
    HARD_BOUNCED,
    SOFT_BOUNCED,
    SUPPRESSED,
    TEMPORARY_CHECK_FAILURE,
    UNSUBSCRIBED,
    validate_emails_batch,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailHealthAuditJob,
    EmailLog,
    Lead,
)
from app.time import utcnow

log = logging.getLogger("quickly.email_health.auditor")

AUDIT_BATCH_SIZE = 100


async def run_campaign_email_health_audit(
    db: AsyncSession,
    audit_job_id: int,
    *,
    batch_size: int = AUDIT_BATCH_SIZE,
    skip_dns: bool = False,
) -> EmailHealthAuditJob:
    """Execute or resume a campaign Email Health audit in durable checkpoints."""
    job = (
        await db.execute(select(EmailHealthAuditJob).where(EmailHealthAuditJob.id == audit_job_id))
    ).scalar_one_or_none()
    if job is None:
        raise RuntimeError(f"EmailHealthAuditJob {audit_job_id} not found")
    if job.status == "cancelled":
        return job

    campaign = (
        await db.execute(
            select(Campaign).where(Campaign.id == job.campaign_id, Campaign.owner_id == job.owner_id)
        )
    ).scalar_one_or_none()
    if campaign is None:
        job.status = "failed"
        job.error_message = "Campaign not found or unauthorized"
        job.finished_at = utcnow()
        await db.commit()
        return job

    job.status = "running"
    if not job.started_at:
        job.started_at = utcnow()

    total = int(
        await db.scalar(
            select(func.count(CampaignLead.id)).where(CampaignLead.campaign_id == campaign.id)
        )
        or 0
    )
    job.total_prospects = total
    await db.commit()

    seen_emails: set[str] = set()
    status_breakdown: dict[str, int] = dict((job.summary or {}).get("status_breakdown") or {})

    try:
        while True:
            await db.refresh(job, attribute_names=["status"])
            if job.status == "cancelled":
                job.finished_at = utcnow()
                await db.commit()
                return job

            batch = (
                await db.execute(
                    select(CampaignLead, Lead)
                    .join(Lead, Lead.id == CampaignLead.lead_id)
                    .where(
                        CampaignLead.campaign_id == campaign.id,
                        CampaignLead.id > int(job.last_campaign_lead_id or 0),
                    )
                    .order_by(CampaignLead.id.asc())
                    .limit(max(10, min(500, batch_size)))
                )
            ).all()

            if not batch:
                break

            emails = [lead.email or "" for _cl, lead in batch]
            lead_ids = [lead.id for _cl, lead in batch]

            # Already contacted in this campaign
            contacted_ids = set(
                (
                    await db.execute(
                        select(EmailLog.lead_id)
                        .where(EmailLog.campaign_id == campaign.id, EmailLog.lead_id.in_(lead_ids))
                        .distinct()
                    )
                ).scalars().all()
            )

            results = await validate_emails_batch(
                emails,
                db=db,
                owner_id=job.owner_id,
                skip_dns=skip_dns,
                persist=True,
            )

            for (cl, lead), vr in zip(batch, results):
                job.processed_prospects = int(job.processed_prospects or 0) + 1
                job.last_campaign_lead_id = cl.id

                norm_em = vr.email
                if norm_em and norm_em in seen_emails:
                    job.duplicate_count = int(job.duplicate_count or 0) + 1
                elif norm_em:
                    seen_emails.add(norm_em)

                if lead.id in contacted_ids:
                    job.already_contacted_count = int(job.already_contacted_count or 0) + 1

                if vr.send_eligibility == ELIGIBILITY_ELIGIBLE:
                    job.eligible_count = int(job.eligible_count or 0) + 1
                elif vr.send_eligibility == ELIGIBILITY_RISKY:
                    job.risky_count = int(job.risky_count or 0) + 1
                elif vr.send_eligibility == ELIGIBILITY_BLOCKED:
                    job.blocked_count = int(job.blocked_count or 0) + 1
                else:
                    job.unknown_count = int(job.unknown_count or 0) + 1

                if vr.status == HARD_BOUNCED:
                    job.hard_bounced_count = int(job.hard_bounced_count or 0) + 1
                elif vr.status == SOFT_BOUNCED:
                    job.soft_bounced_count = int(job.soft_bounced_count or 0) + 1
                elif vr.status == SUPPRESSED:
                    job.suppressed_count = int(job.suppressed_count or 0) + 1
                elif vr.status == UNSUBSCRIBED:
                    job.unsubscribed_count = int(job.unsubscribed_count or 0) + 1
                elif vr.status == TEMPORARY_CHECK_FAILURE:
                    job.temporary_failure_count = int(job.temporary_failure_count or 0) + 1

                status_breakdown[vr.status] = int(status_breakdown.get(vr.status, 0)) + 1

            job.summary = {"status_breakdown": status_breakdown}
            await db.commit()

        job.status = "completed"
        job.finished_at = utcnow()
        job.summary = {"status_breakdown": status_breakdown}
        await db.commit()
        return job
    except Exception as exc:
        log.exception("Email health audit job %s failed", audit_job_id)
        await db.rollback()
        job = (
            await db.execute(select(EmailHealthAuditJob).where(EmailHealthAuditJob.id == audit_job_id))
        ).scalar_one()
        job.status = "failed"
        job.error_message = str(exc)[:1000]
        job.finished_at = utcnow()
        await db.commit()
        return job
