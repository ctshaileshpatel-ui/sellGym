"""Campaigns and sequences API routes."""
# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import asyncio
import csv
import io
import json
import logging
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import String, case, cast, delete, func, or_, select
from sqlalchemy.orm import selectinload
from datetime import date
from typing import Annotated, Any, List, Literal, Optional

from app import time as time_provider
from app.auth import ensure_owner, get_current_user, owner_clause
from app.database import get_db
from app.email_html import normalize_email_html
from app.models import (
    BackgroundJob,
    Campaign,
    Sequence,
    SequenceVariant,
    CampaignLead,
    QueueSlot,
    Lead,
    LeadUnsubscribeToken,
    Inbox,
    EmailLog,
    CampaignInbox,
    LeadReply,
    CustomEmailOverride,
    User,
)
from app.campaign_lead_status import (
    ENROLLMENT_STATUSES,
    LEAD_INTERESTS,
    campaign_lead_may_receive_sends,
    campaign_lead_schedule_eligibility_clause,
    normalize_interest,
)
from app.schemas import (
    CampaignApprovalAction,
    CampaignCreate,
    CampaignUpdate,
    CampaignResponse,
    CampaignLeadAdd,
    CampaignLeadEnrollmentPatch,
    SequenceCreate,
    SequenceUpdate,
    SequenceResponse,
    SequenceVariantCreate,
    SequenceVariantUpdate,
    SequenceVariantResponse,
    CustomEmailWrite,
    LeadSelectionRequest,
)
from app.csv_import import (
    IMPORT_MAX_BYTES,
    CsvImportError,
    CsvLeadReader,
    apply_campaign_lead_add_options,
    delete_staged_import,
    preview_csv_import,
    process_csv_import,
    purge_stale_staged_imports,
    stage_csv_bytes,
)
from app.durable_jobs import enqueue_job
from app.lead_inbox_resolution import from_inbox_email_by_lead_campaign
from app.routers.leads import _csv_chunk, _fetch_lead_interactions_batch
from app.queue_ops import reserve_new_leads
from app.sql_search import name_search_pattern

log = logging.getLogger("quickly.routes")

_CAMPAIGN_LEADS_CSV_BUILTIN = (
    "email",
    "name",
    "status",
    "interest",
    "email_verification_status",
    "opened",
    "clicked",
    "replied",
)

async def _verify_campaign_path_owner(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    raw_cid = request.path_params.get("campaign_id")
    if raw_cid is not None:
        try:
            cid = int(raw_cid)
        except (TypeError, ValueError):
            return
        res = await db.execute(select(Campaign).where(Campaign.id == cid))
        ensure_owner(res.scalar_one_or_none(), user, "Campaign not found")


router = APIRouter(
    prefix="/api/campaigns",
    tags=["campaigns"],
    dependencies=[Depends(_verify_campaign_path_owner)],
)


def _campaign_to_response(
    campaign: Campaign,
    inbox_ids: list[int],
    stats: dict | None = None,
) -> CampaignResponse:
    # ``stats`` is a map with keys matching the fields of CampaignStats
    if stats is None:
        stats = {}
    return CampaignResponse(
        id=campaign.id,
        public_id=campaign.public_id or str(campaign.id),
        name=campaign.name,
        inbox_ids=inbox_ids,
        sending_days=campaign.sending_days or [0, 1, 2, 3, 4],
        sending_hours_start=campaign.sending_hours_start or "09:00",
        sending_hours_end=campaign.sending_hours_end or "17:00",
        stop_on_reply=campaign.stop_on_reply,
        paused=campaign.paused if hasattr(campaign, 'paused') else True,
        status=getattr(campaign, 'status', None) or ('paused' if getattr(campaign, 'paused', True) else 'active'),
        approval_status=getattr(campaign, 'approval_status', 'DRAFT') or 'DRAFT',
        approved_by_user_id=getattr(campaign, 'approved_by_user_id', None),
        approved_at=getattr(campaign, 'approved_at', None),
        config_version=int(getattr(campaign, 'config_version', 1) or 1),
        approved_version=getattr(campaign, 'approved_version', None),
        schedule_mode=getattr(campaign, 'schedule_mode', 'sender_timezone') or 'sender_timezone',
        fallback_timezone=getattr(campaign, 'fallback_timezone', None) or 'UTC',
        priority=campaign.priority if hasattr(campaign, 'priority') else 0,
        track_opens=bool(getattr(campaign, 'track_opens', False)),
        track_clicks=bool(getattr(campaign, 'track_clicks', False)),
        add_unsubscribe_header=bool(getattr(campaign, 'add_unsubscribe_header', True)),
        add_one_click_unsubscribe=bool(getattr(campaign, 'add_one_click_unsubscribe', True)),
        send_first_as_text=bool(getattr(campaign, 'send_first_as_text', False)),
        send_all_as_text=bool(getattr(campaign, 'send_all_as_text', False)),
        timezone=getattr(campaign, 'timezone', None),
        match_lead_provider=bool(getattr(campaign, 'match_lead_provider', False)),
        custom_sequence_mode=getattr(campaign, 'custom_sequence_mode', 'wait_for_all'),
        created_at=campaign.created_at,
        stats=stats,
    )


async def _get_inbox_ids_for_campaigns(db: AsyncSession, campaign_ids: list[int]) -> dict[int, list[int]]:
    if not campaign_ids:
        return {}
    result = await db.execute(
        select(CampaignInbox.campaign_id, CampaignInbox.inbox_id)
        .where(CampaignInbox.campaign_id.in_(campaign_ids))
        .order_by(CampaignInbox.position, CampaignInbox.inbox_id)
    )
    rows = result.all()
    out: dict[int, list[int]] = {cid: [] for cid in campaign_ids}
    for cid, iid in rows:
        out[cid].append(iid)
    return out


async def _campaign_stats_for(db: AsyncSession, campaign_ids: list[int]) -> dict[int, dict]:
    """Grouped per-campaign counts for exactly the campaigns in one page."""
    stats_map: dict[int, dict] = {}
    if campaign_ids:
        # lead counts.  only active leads are considered for progress; a
        # replied/unsubscribed/bounced lead will have its status changed and
        # therefore no longer contributes to the denominator used by the
        # frontend progress bar.  (``CampaignLead`` rows are not deleted so we
        # can still reference the historical total if needed elsewhere, but
        # analytics should focus on remaining work.)
        _eligible_cl = campaign_lead_schedule_eligibility_clause()
        res = await db.execute(
            select(CampaignLead.campaign_id, func.count())
            .join(Lead, CampaignLead.lead_id == Lead.id)
            .join(Campaign, Campaign.id == CampaignLead.campaign_id)
            .where(CampaignLead.campaign_id.in_(campaign_ids), _eligible_cl)
            .group_by(CampaignLead.campaign_id)
        )
        for cid, cnt in res.all():
            stats_map.setdefault(cid, {})["total_leads"] = cnt

        # consolidated email counts (sent + opened + clicked in one pass)
        res = await db.execute(
            select(
                EmailLog.campaign_id,
                func.count(EmailLog.id),
                func.coalesce(func.sum(case((EmailLog.opened.is_(True), 1), else_=0)), 0),
                func.coalesce(func.sum(case((EmailLog.clicked.is_(True), 1), else_=0)), 0),
            )
            .where(EmailLog.campaign_id.in_(campaign_ids))
            .group_by(EmailLog.campaign_id)
        )
        for cid, cnt, opened_cnt, clicked_cnt in res.all():
            bucket = stats_map.setdefault(cid, {})
            bucket["emails_sent"] = int(cnt or 0)
            bucket["open_rate"] = int(opened_cnt or 0)
            bucket["click_rate"] = int(clicked_cnt or 0)

        # pending scheduled emails (queue slots)
        res = await db.execute(
            select(CampaignLead.campaign_id, func.count(QueueSlot.id))
            .join(QueueSlot, QueueSlot.campaign_lead_id == CampaignLead.id)
            .join(Lead, CampaignLead.lead_id == Lead.id)
            .join(Campaign, Campaign.id == CampaignLead.campaign_id)
            .where(CampaignLead.campaign_id.in_(campaign_ids), _eligible_cl)
            .group_by(CampaignLead.campaign_id)
        )
        for cid, cnt in res.all():
            stats_map.setdefault(cid, {})["scheduled"] = cnt
        # reply counts (strictly HUMAN_REPLY, unique replying leads, excluding OOO/auto/bounce/unsub)
        res = await db.execute(
            select(LeadReply.campaign_id, func.count(func.distinct(LeadReply.lead_id)))
            .join(
                CampaignLead,
                (LeadReply.lead_id == CampaignLead.lead_id)
                & (LeadReply.campaign_id == CampaignLead.campaign_id),
            )
            .where(
                LeadReply.campaign_id.in_(campaign_ids),
                LeadReply.classification == "HUMAN_REPLY",
                or_(
                    CampaignLead.enrollment_status.is_(None),
                    CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
                ),
                or_(
                    CampaignLead.interest_status.is_(None),
                    CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
                ),
            )
            .group_by(LeadReply.campaign_id)
        )
        for cid, cnt in res.all():
            stats_map.setdefault(cid, {})["replies"] = cnt
        # sequence counts (for calculating potential total emails)
        res = await db.execute(
            select(Sequence.campaign_id, func.count())
            .where(Sequence.campaign_id.in_(campaign_ids))
            .group_by(Sequence.campaign_id)
        )
        for cid, cnt in res.all():
            stats_map.setdefault(cid, {})["sequences"] = cnt

        # consolidated enrollment_status counts per campaign
        res = await db.execute(
            select(
                CampaignLead.campaign_id,
                CampaignLead.enrollment_status,
                func.count(CampaignLead.id),
            )
            .where(
                CampaignLead.campaign_id.in_(campaign_ids),
                CampaignLead.enrollment_status.in_(
                    ["bounced", "unsubscribed", "needs_custom_email"]
                ),
            )
            .group_by(CampaignLead.campaign_id, CampaignLead.enrollment_status)
        )
        for cid, status_val, cnt in res.all():
            stats_map.setdefault(cid, {})[status_val] = int(cnt or 0)
    # convert raw counts stored in open_rate/click_rate keys into fractions
    for cid, stats in stats_map.items():
        sent = stats.get("emails_sent", 0) or 0
        if sent > 0:
            if "open_rate" in stats:
                stats["open_rate"] = stats["open_rate"] / sent
            if "click_rate" in stats:
                stats["click_rate"] = stats["click_rate"] / sent
        else:
            stats["open_rate"] = stats.get("open_rate", 0)
            stats["click_rate"] = stats.get("click_rate", 0)

    return stats_map


_CAMPAIGN_SORTS = {
    "priority": (Campaign.priority, Campaign.id),
    "name": (func.lower(Campaign.name), Campaign.id),
    "created": (Campaign.created_at.desc(), Campaign.id),
}


@router.get("", response_model=None)
async def list_campaigns(
    page: int | None = None,
    page_size: int | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[Literal["priority", "name", "created"], Query()] = "priority",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Campaigns with the same stats the list view shows.

    Without ``page``/``page_size``: a plain list in priority order, as in 2.7.
    With either: ``{items, total, page, page_size}``, where ``sort`` and
    ``page_size`` bound the payload and query count.
    """
    filters = [owner_clause(Campaign, user)]
    if search and search.strip():
        filters.append(Campaign.name.ilike(name_search_pattern(search), escape="\\"))

    if page is None and page_size is None:
        result = await db.execute(
            select(Campaign).where(*filters).order_by(Campaign.priority, Campaign.id)
        )
        campaigns = list(result.scalars().all())
        campaign_ids = [c.id for c in campaigns]
        inbox_map = await _get_inbox_ids_for_campaigns(db, campaign_ids)
        stats_map = await _campaign_stats_for(db, campaign_ids)
        return [
            _campaign_to_response(c, inbox_map.get(c.id, []), stats_map.get(c.id))
            for c in campaigns
        ]

    page = max(1, page or 1)
    page_size = min(max(1, page_size or 50), 200)
    total = await db.scalar(
        select(func.count()).select_from(Campaign).where(*filters)
    )
    result = await db.execute(
        select(Campaign)
        .where(*filters)
        .order_by(*_CAMPAIGN_SORTS[sort])
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    campaigns = list(result.scalars().all())
    campaign_ids = [c.id for c in campaigns]
    inbox_map = await _get_inbox_ids_for_campaigns(db, campaign_ids)
    stats_map = await _campaign_stats_for(db, campaign_ids)

    return {
        "items": [
            _campaign_to_response(c, inbox_map.get(c.id, []), stats_map.get(c.id))
            for c in campaigns
        ],
        "total": int(total or 0),
        "page": page,
        "page_size": page_size,
    }


@router.get("/options")
async def campaign_options(
    search: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Lightweight campaign list for dropdowns and pickers.

    Returns just id/name/paused/priority so it can stay bounded: callers pass a
    search term for anything beyond ``limit`` rows.
    """
    stmt = select(Campaign.id, Campaign.name, Campaign.paused, Campaign.priority).where(
        owner_clause(Campaign, user)
    )
    if search and search.strip():
        stmt = stmt.where(Campaign.name.ilike(name_search_pattern(search), escape="\\"))
    rows = (
        await db.execute(stmt.order_by(Campaign.priority, Campaign.id).limit(limit))
    ).all()
    return [
        {"id": cid, "name": name, "paused": bool(paused), "priority": priority}
        for cid, name, paused, priority in rows
    ]


# utility used by Settings.jsx before changing strategy – the front end can
# ask for confirmation when there are active leads that would be
# re-scheduled by a strategy switch.
@router.get("/has-leads")
async def campaigns_have_leads(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return whether any campaign currently contains enrolled leads.

    The frontend periodically calls this when the scheduling strategy is
    about to be changed so that the user can be warned before triggering a
    potentially expensive global recalculation.
    """
    # counting rows is cheaper than loading objects
    result = await db.execute(
        select(func.count(CampaignLead.id))
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .where(owner_clause(Campaign, user))
    )
    count = result.scalar() or 0
    return {"has_leads": bool(count)}


@router.post("", response_model=CampaignResponse)
async def create_campaign(
    data: CampaignCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.billing import enforce_send_quota_or_raise

    if data.inbox_ids:
        owned_cnt = await db.scalar(
            select(func.count(Inbox.id)).where(
                Inbox.id.in_(data.inbox_ids),
                owner_clause(Inbox, user),
            )
        )
        if int(owned_cnt or 0) != len(set(data.inbox_ids)):
            raise HTTPException(404, "One or more inboxes not found")
    sched_mode = (getattr(data, "schedule_mode", None) or "sender_timezone").strip().lower()
    if sched_mode not in ("sender_timezone", "prospect_local_timezone"):
        sched_mode = "sender_timezone"
    # Always require explicit user approval before any campaign may start sending.
    campaign = Campaign(
        owner_id=user.id,
        name=data.name,
        sending_days=data.sending_days,
        sending_hours_start=data.sending_hours_start,
        sending_hours_end=data.sending_hours_end,
        stop_on_reply=data.stop_on_reply,
        paused=True,
        status="draft",
        approval_status="DRAFT",
        approved_by_user_id=None,
        approved_at=None,
        config_version=1,
        approved_version=None,
        schedule_mode=sched_mode,
        fallback_timezone=getattr(data, "fallback_timezone", None) or "UTC",
        priority=data.priority,
        track_opens=data.track_opens,
        track_clicks=data.track_clicks,
        add_unsubscribe_header=data.add_unsubscribe_header,
        add_one_click_unsubscribe=data.add_one_click_unsubscribe,
        send_first_as_text=data.send_first_as_text,
        send_all_as_text=data.send_all_as_text,
        timezone=data.timezone,
        match_lead_provider=data.match_lead_provider,
        custom_sequence_mode=data.custom_sequence_mode,
    )
    db.add(campaign)
    await db.flush()
    for pos, inbox_id in enumerate(data.inbox_ids):
        db.add(CampaignInbox(campaign_id=campaign.id, inbox_id=inbox_id, position=pos))
    await db.refresh(campaign)
    return _campaign_to_response(campaign, list(data.inbox_ids))


class CampaignReorder(BaseModel):
    """Body for POST /api/campaigns/reorder — explicit priority ordering.

    ``campaign_ids`` is the desired order from highest-priority (index 0) to
    lowest.  Each campaign's ``priority`` column is set to its index in this
    list so that ``priority=0`` == highest priority.
    """
    campaign_ids: List[int]


@router.post("/reorder")
async def reorder_campaigns(
    data: CampaignReorder,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Set the priority order of campaigns used by the priority-based scheduling strategy.

    Pass a list of all campaign IDs in the desired order (highest priority first).
    Each campaign's ``priority`` is updated to its position in the list (0 = highest).
    """
    if not data.campaign_ids:
        raise HTTPException(400, "campaign_ids must not be empty")

    result = await db.execute(
        select(Campaign).where(Campaign.id.in_(data.campaign_ids), owner_clause(Campaign, user))
    )
    campaigns_by_id = {c.id: c for c in result.scalars().all()}

    missing = [cid for cid in data.campaign_ids if cid not in campaigns_by_id]
    if missing:
        raise HTTPException(404, f"Campaign IDs not found: {missing}")

    for priority_index, cid in enumerate(data.campaign_ids):
        campaigns_by_id[cid].priority = priority_index

    await db.flush()
    log.info(
        "reorder_campaigns: updated priority for %d campaigns -> %s",
        len(data.campaign_ids),
        {cid: idx for idx, cid in enumerate(data.campaign_ids)},
    )
    # changing campaign order affects scheduling;
    await db.commit()
    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)
    return {"ok": True, "order": data.campaign_ids}


@router.get("/{campaign_id}", response_model=CampaignResponse)
async def get_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    # compute stats for single campaign
    stats: dict = {}
    _one_eligible = campaign_lead_schedule_eligibility_clause()
    res = await db.execute(
        select(func.count())
        .select_from(CampaignLead)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .where(CampaignLead.campaign_id == campaign_id, _one_eligible)
    )
    stats["total_leads"] = res.scalar() or 0
    # emails
    res = await db.execute(
        select(func.count())
        .select_from(EmailLog)
        .where(EmailLog.campaign_id == campaign_id)
    )
    stats["emails_sent"] = res.scalar() or 0
    # scheduled
    res = await db.execute(
        select(func.count(QueueSlot.id))
        .select_from(QueueSlot)
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .join(Campaign, Campaign.id == CampaignLead.campaign_id)
        .where(CampaignLead.campaign_id == campaign_id, _one_eligible)
    )
    stats["scheduled"] = res.scalar() or 0
    # replies (strictly HUMAN_REPLY, unique replying leads, excluding OOO/auto/bounce/unsub)
    res = await db.execute(
        select(func.count(func.distinct(LeadReply.lead_id)))
        .select_from(LeadReply)
        .join(
            CampaignLead,
            (LeadReply.lead_id == CampaignLead.lead_id)
            & (LeadReply.campaign_id == CampaignLead.campaign_id),
        )
        .where(
            LeadReply.campaign_id == campaign_id,
            LeadReply.classification == "HUMAN_REPLY",
            or_(
                CampaignLead.enrollment_status.is_(None),
                CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
            ),
            or_(
                CampaignLead.interest_status.is_(None),
                CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
            ),
        )
    )
    stats["replies"] = res.scalar() or 0
    # sequences
    res = await db.execute(
        select(func.count())
        .select_from(Sequence)
        .where(Sequence.campaign_id == campaign_id)
    )
    stats["sequences"] = res.scalar() or 0
    # needs_custom_email count
    res = await db.execute(
        select(func.count())
        .select_from(CampaignLead)
        .where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.enrollment_status == "needs_custom_email",
        )
    )
    stats["needs_custom_email"] = res.scalar() or 0
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []), stats)


@router.delete("/{campaign_id}")
async def delete_campaign(
    campaign_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = ensure_owner(result.scalar_one_or_none(), user, "Campaign not found")

    # Gather lead IDs belonging to this campaign (scoped to campaign owner)
    cl_res = await db.execute(
        select(CampaignLead.id, CampaignLead.lead_id).where(CampaignLead.campaign_id == campaign_id)
    )
    cl_pairs = cl_res.all()
    cl_ids = [r[0] for r in cl_pairs]
    lead_ids = [r[1] for r in cl_pairs]

    # Explicitly clear child tables lacking ON DELETE CASCADE on PostgreSQL so
    # deleting a campaign with historical sends, opens, clicks, overrides, or
    # queued slots succeeds reliably without FK violations.
    from app.models import EmailClick, EmailOpen, TrackedLink

    if cl_ids:
        await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids)))

    log_ids = list(
        (await db.execute(select(EmailLog.id).where(EmailLog.campaign_id == campaign_id))).scalars().all()
    )
    if log_ids:
        await db.execute(delete(EmailOpen).where(EmailOpen.email_log_id.in_(log_ids)))
        await db.execute(delete(EmailClick).where(EmailClick.email_log_id.in_(log_ids)))
        await db.execute(delete(TrackedLink).where(TrackedLink.email_log_id.in_(log_ids)))

    seq_ids = list(
        (await db.execute(select(Sequence.id).where(Sequence.campaign_id == campaign_id))).scalars().all()
    )
    if seq_ids:
        await db.execute(delete(CustomEmailOverride).where(CustomEmailOverride.sequence_id.in_(seq_ids)))
        await db.execute(delete(SequenceVariant).where(SequenceVariant.sequence_id.in_(seq_ids)))

    await db.execute(delete(LeadUnsubscribeToken).where(LeadUnsubscribeToken.campaign_id == campaign_id))
    await db.execute(delete(LeadReply).where(LeadReply.campaign_id == campaign_id))
    await db.execute(delete(EmailLog).where(EmailLog.campaign_id == campaign_id))
    await db.execute(delete(Sequence).where(Sequence.campaign_id == campaign_id))
    await db.execute(delete(CampaignInbox).where(CampaignInbox.campaign_id == campaign_id))
    await db.execute(delete(CampaignLead).where(CampaignLead.campaign_id == campaign_id))

    camp_name = campaign.name
    camp_owner = campaign.owner_id
    await db.delete(campaign)
    await db.flush()

    orphan_ids: list[int] = []
    if lead_ids:
        res2 = await db.execute(
            select(CampaignLead.lead_id)
            .where(CampaignLead.lead_id.in_(lead_ids))
            .group_by(CampaignLead.lead_id)
        )
        remaining = {r[0] for r in res2.all()}
        orphan_ids = [lid for lid in lead_ids if lid not in remaining]

    if orphan_ids:
        # Preserve unsubscribed/bounced suppression contacts AND their audit history;
        # only delete orphan non-suppressed leads owned by this tenant.
        deletable_orphan_ids = list(
            (
                await db.execute(
                    select(Lead.id).where(
                        Lead.id.in_(orphan_ids),
                        Lead.owner_id == camp_owner,
                        Lead.status.notin_(("unsubscribed", "bounced")),
                    )
                )
            )
            .scalars()
            .all()
        )
        if deletable_orphan_ids:
            orphan_log_ids = list(
                (await db.execute(select(EmailLog.id).where(EmailLog.lead_id.in_(deletable_orphan_ids)))).scalars().all()
            )
            if orphan_log_ids:
                await db.execute(delete(EmailOpen).where(EmailOpen.email_log_id.in_(orphan_log_ids)))
                await db.execute(delete(EmailClick).where(EmailClick.email_log_id.in_(orphan_log_ids)))
                await db.execute(delete(TrackedLink).where(TrackedLink.email_log_id.in_(orphan_log_ids)))
                await db.execute(delete(EmailLog).where(EmailLog.id.in_(orphan_log_ids)))
            await db.execute(delete(LeadReply).where(LeadReply.lead_id.in_(deletable_orphan_ids)))
            await db.execute(delete(LeadUnsubscribeToken).where(LeadUnsubscribeToken.lead_id.in_(deletable_orphan_ids)))
            await db.execute(
                delete(Lead).where(
                    Lead.id.in_(deletable_orphan_ids),
                    Lead.owner_id == camp_owner,
                )
            )
            log.info("delete_campaign: cleaned up orphan non-suppressed leads (count=%s)", len(deletable_orphan_ids))

    log.info("delete_campaign: deleted campaign id=%s (%s)", campaign_id, camp_name)
    return {"ok": True}


@router.patch("/{campaign_id}", response_model=CampaignResponse)
async def update_campaign(
    campaign_id: int,
    data: CampaignUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    from app.campaign_approval import invalidate_campaign_approval, is_campaign_authorized_to_send

    needs_global_recalc = False
    critical_config_changed = False
    if data.name is not None:
        campaign.name = data.name
    if data.inbox_ids is not None:
        if data.inbox_ids:
            owned_cnt = await db.scalar(
                select(func.count(Inbox.id)).where(
                    Inbox.id.in_(data.inbox_ids),
                    owner_clause(Inbox, user),
                )
            )
            if int(owned_cnt or 0) != len(set(data.inbox_ids)):
                raise HTTPException(404, "One or more inboxes not found")
        existing_ids = set(
            (await db.execute(select(CampaignInbox.inbox_id).where(CampaignInbox.campaign_id == campaign_id))).scalars().all()
        )
        await db.execute(delete(CampaignInbox).where(CampaignInbox.campaign_id == campaign_id))
        await db.flush()
        for pos, inbox_id in enumerate(data.inbox_ids):
            db.add(CampaignInbox(campaign_id=campaign_id, inbox_id=inbox_id, position=pos))
        await db.flush()
        if existing_ids != set(data.inbox_ids):
            critical_config_changed = True
        log.info("Campaign %s inbox list changed; triggering queue recalculation", campaign_id)
        cl_res = await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
        cl_ids = [r[0] for r in cl_res.all()]
        if cl_ids:
            needs_global_recalc = True

    schedule_changed = False
    if data.sending_days is not None and data.sending_days != campaign.sending_days:
        campaign.sending_days = data.sending_days
        schedule_changed = True
    if data.sending_hours_start is not None and data.sending_hours_start != campaign.sending_hours_start:
        campaign.sending_hours_start = data.sending_hours_start
        schedule_changed = True
    if data.sending_hours_end is not None and data.sending_hours_end != campaign.sending_hours_end:
        campaign.sending_hours_end = data.sending_hours_end
        schedule_changed = True

    if schedule_changed:
        critical_config_changed = True
        await db.flush()
        log.info("Campaign %s sending schedule changed; triggering queue recalculation", campaign_id)
        cl_res = await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
        cl_ids = [r[0] for r in cl_res.all()]
        if cl_ids:
            needs_global_recalc = True

    if data.stop_on_reply is not None and data.stop_on_reply != campaign.stop_on_reply:
        campaign.stop_on_reply = data.stop_on_reply
        critical_config_changed = True

    if getattr(data, "schedule_mode", None) is not None:
        sm = str(data.schedule_mode).strip().lower()
        if sm not in ("sender_timezone", "prospect_local_timezone"):
            raise HTTPException(400, "Invalid schedule_mode; must be sender_timezone or prospect_local_timezone")
        if sm != getattr(campaign, "schedule_mode", "sender_timezone"):
            campaign.schedule_mode = sm
            critical_config_changed = True
            needs_global_recalc = True

    if getattr(data, "fallback_timezone", None) is not None:
        fb = data.fallback_timezone.strip() if data.fallback_timezone else "UTC"
        if fb != getattr(campaign, "fallback_timezone", "UTC"):
            campaign.fallback_timezone = fb
            critical_config_changed = True
            needs_global_recalc = True

    if data.paused is not None:
        if data.paused is False:
            if critical_config_changed or not is_campaign_authorized_to_send(
                # temporarily inspect if approval exists for current config_version
                campaign
            )[0]:
                # Never allow unapproved activation via PATCH
                if (
                    str(getattr(campaign, "approval_status", "DRAFT") or "").upper() != "APPROVED"
                    or getattr(campaign, "approved_version", None) != getattr(campaign, "config_version", 1)
                    or critical_config_changed
                ):
                    raise HTTPException(
                        400,
                        "Campaign must be explicitly reviewed and confirmed via Start Campaign before sending.",
                    )
            from app.billing import enforce_send_quota_or_raise

            await enforce_send_quota_or_raise(db, user)
            campaign.paused = False
            campaign.status = "active"
            needs_global_recalc = True
        else:
            old_paused = campaign.paused
            campaign.paused = True
            campaign.status = "paused"
            if str(getattr(campaign, "approval_status", "")).upper() == "APPROVED":
                campaign.approval_status = "PAUSED"
            if old_paused is False:
                needs_global_recalc = True
    if data.priority is not None:
        campaign.priority = data.priority
        # Changing priority affects the order campaigns are scheduled, so
        # rebuild globally.
        needs_global_recalc = True
    # Tracking and delivery options (no queue recalculation needed)
    if data.track_opens is not None:
        campaign.track_opens = data.track_opens
    if data.track_clicks is not None:
        campaign.track_clicks = data.track_clicks
    if data.add_unsubscribe_header is not None:
        campaign.add_unsubscribe_header = data.add_unsubscribe_header
    if data.add_one_click_unsubscribe is not None:
        campaign.add_one_click_unsubscribe = data.add_one_click_unsubscribe
    if data.send_first_as_text is not None:
        campaign.send_first_as_text = data.send_first_as_text
    if data.send_all_as_text is not None:
        campaign.send_all_as_text = data.send_all_as_text
    if data.match_lead_provider is not None:
        old_match = getattr(campaign, 'match_lead_provider', False)
        campaign.match_lead_provider = data.match_lead_provider
        if old_match != data.match_lead_provider:
            # Inbox assignment logic changed; rebuild queue so leads get the right inbox
            await db.flush()
            log.info(
                "Campaign %s match_lead_provider changed (%s -> %s); triggering queue recalculation",
                campaign_id, old_match, data.match_lead_provider,
            )
            needs_global_recalc = True
    if data.custom_sequence_mode is not None:
        old_mode = getattr(campaign, 'custom_sequence_mode', 'wait_for_all')
        campaign.custom_sequence_mode = data.custom_sequence_mode
        if old_mode != data.custom_sequence_mode:
            await db.flush()
            log.info(
                "Campaign %s custom_sequence_mode changed (%s -> %s); triggering queue recalculation",
                campaign_id, old_mode, data.custom_sequence_mode,
            )
            # Mode change affects which leads are eligible for scheduling.
            # Always run reconcile so statuses match the new mode, then recalc.
            await reconcile_personalized_status(db, campaign_id, background_tasks)
            needs_global_recalc = True
    if data.timezone is not None:
        old_tz = campaign.timezone
        campaign.timezone = data.timezone if data.timezone else None
        if campaign.timezone != old_tz:
            critical_config_changed = True
            await db.flush()
            log.info("Campaign %s timezone changed (%s -> %s); triggering queue recalculation", campaign_id, old_tz, campaign.timezone)
            needs_global_recalc = True
    if critical_config_changed:
        if invalidate_campaign_approval(campaign):
            needs_global_recalc = True
            log.info("Campaign %s approval invalidated due to critical settings update (new version=%s)", campaign_id, campaign.config_version)
    await db.flush()
    if needs_global_recalc:
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate

        await enqueue_global_recalculate(background_tasks)
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    await db.commit()
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))


@router.post("/{campaign_id}/duplicate", response_model=CampaignResponse)
async def duplicate_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    """Create a copy of a campaign with all its sequences, but no enrolled leads."""
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    original = result.scalar_one_or_none()
    if not original:
        raise HTTPException(404, "Campaign not found")
    
    # Get inbox associations
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    inbox_ids = inbox_map.get(campaign_id, [])
    
    # Get sequences
    seq_result = await db.execute(
        select(Sequence).where(Sequence.campaign_id == campaign_id).order_by(Sequence.position)
    )
    sequences = seq_result.scalars().all()
    
    # Create new campaign (always starts safely in DRAFT requiring approval)
    new_campaign = Campaign(
        owner_id=original.owner_id,
        name=f"{original.name} (Copy)",
        paused=True,
        status="draft",
        approval_status="DRAFT",
        config_version=1,
        approved_version=None,
        schedule_mode=getattr(original, "schedule_mode", "sender_timezone") or "sender_timezone",
        fallback_timezone=getattr(original, "fallback_timezone", None) or "UTC",
        sending_days=original.sending_days,
        sending_hours_start=original.sending_hours_start,
        sending_hours_end=original.sending_hours_end,
        wait_minutes_between=original.wait_minutes_between,
        stop_on_reply=original.stop_on_reply,
        timezone=original.timezone,
        track_opens=original.track_opens,
        track_clicks=original.track_clicks,
        add_unsubscribe_header=original.add_unsubscribe_header,
        add_one_click_unsubscribe=original.add_one_click_unsubscribe,
        send_first_as_text=original.send_first_as_text,
        send_all_as_text=original.send_all_as_text,
        match_lead_provider=original.match_lead_provider,
        custom_sequence_mode=getattr(original, 'custom_sequence_mode', 'wait_for_all'),
    )
    db.add(new_campaign)
    await db.flush()
    
    # Copy inbox associations
    for pos, inbox_id in enumerate(inbox_ids):
        db.add(CampaignInbox(campaign_id=new_campaign.id, inbox_id=inbox_id, position=pos))
    
    # Copy sequences
    for seq in sequences:
        new_seq = Sequence(
            campaign_id=new_campaign.id,
            position=seq.position,
            subject=seq.subject,
            body=seq.body,
            wait_days_after_previous=seq.wait_days_after_previous,
            is_html=seq.is_html,
            preview_text=seq.preview_text,
            sequence_type=getattr(seq, "sequence_type", "standard"),
            fallback_subject=getattr(seq, "fallback_subject", None),
            fallback_body=getattr(seq, "fallback_body", None),
        )
        db.add(new_seq)
    
    await db.flush()
    await db.refresh(new_campaign)
    log.info("duplicate_campaign: original=%s new=%s sequences=%d", campaign_id, new_campaign.id, len(sequences))
    
    return _campaign_to_response(new_campaign, inbox_ids)


# ---- Sequences ----
async def _apply_sequence_studio_fields(
    db: AsyncSession,
    seq: Sequence,
    data: Any,
    campaign_owner_id: int | None,
    *,
    is_create: bool = False,
) -> None:
    """Persist template/signature links + snapshots cleanly on create/update."""
    from app.models import EmailSignature, EmailTemplate
    from app.studio_sanitizer import sanitize_studio_html

    fields_set = getattr(data, "model_fields_set", set())

    if is_create or "studio_settings_json" in fields_set:
        if data.studio_settings_json is not None:
            seq.studio_settings_json = data.studio_settings_json

    if is_create or "template_id" in fields_set:
        if data.template_id is None:
            if "template_id" in fields_set:
                seq.template_id = None
        else:
            tpl = await db.get(EmailTemplate, int(data.template_id))
            if tpl is None or (
                not tpl.is_system
                and campaign_owner_id is not None
                and tpl.owner_id != campaign_owner_id
            ):
                raise HTTPException(404, "Template not found")
            seq.template_id = tpl.id
            if data.template_snapshot_json is None and "template_snapshot_json" not in fields_set:
                seq.template_snapshot_json = dict(tpl.design_json or {})

    if is_create or "template_snapshot_json" in fields_set:
        if data.template_snapshot_json is not None:
            snap = dict(data.template_snapshot_json)
            if isinstance(snap.get("body_html"), str):
                snap["body_html"] = sanitize_studio_html(snap["body_html"])
            seq.template_snapshot_json = snap
        elif "template_snapshot_json" in fields_set and data.template_id is None:
            seq.template_snapshot_json = None

    if is_create or "signature_mode" in fields_set:
        mode = (getattr(data, "signature_mode", None) or "default").strip().lower()
        if mode not in ("default", "specific", "none"):
            raise HTTPException(422, "signature_mode must be 'default', 'specific', or 'none'")
        seq.signature_mode = mode

    if is_create or "signature_id" in fields_set:
        if data.signature_id is None:
            if "signature_id" in fields_set:
                seq.signature_id = None
        else:
            sig = await db.get(EmailSignature, int(data.signature_id))
            if sig is None or (
                campaign_owner_id is not None and sig.owner_id != campaign_owner_id
            ):
                raise HTTPException(404, "Signature not found")
            seq.signature_id = sig.id
            if data.signature_snapshot_json is None and "signature_snapshot_json" not in fields_set:
                seq.signature_snapshot_json = {
                    "layout_key": sig.layout_key,
                    "fields_json": sig.fields_json,
                    "socials_json": sig.socials_json,
                    "style_json": sig.style_json,
                }

    if is_create or "signature_snapshot_json" in fields_set:
        if data.signature_snapshot_json is not None:
            seq.signature_snapshot_json = dict(data.signature_snapshot_json)


@router.get("/{campaign_id}/sequences", response_model=list[SequenceResponse])
async def list_sequences(campaign_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Sequence)
        .options(selectinload(Sequence.variants))
        .where(Sequence.campaign_id == campaign_id)
        .order_by(Sequence.position)
    )
    return result.scalars().all()


@router.post("/{campaign_id}/sequences", response_model=SequenceResponse)
async def create_sequence(
    campaign_id: int,
    data: SequenceCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    # Verify campaign exists
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    seq = Sequence(
        campaign_id=campaign_id,
        position=data.position,
        subject=data.subject,
        body=data.body,
        wait_days_after_previous=data.wait_days_after_previous,
        is_html=data.is_html,
        preview_text=data.preview_text,
        sequence_type=getattr(data, "sequence_type", "standard"),
        fallback_subject=data.fallback_subject,
        fallback_body=data.fallback_body,
    )
    await _apply_sequence_studio_fields(db, seq, data, campaign.owner_id, is_create=True)
    db.add(seq)
    await db.flush()
    log.info("create_sequence: campaign=%s position=%s type=%s id=%s", campaign_id, data.position, seq.sequence_type, seq.id)
    from app.campaign_approval import invalidate_campaign_approval

    invalidate_campaign_approval(campaign)
    from app.queue_logic import reopen_completed_leads_for_new_steps
    await reopen_completed_leads_for_new_steps(db, campaign_id)

    # If this is a personalized sequence, reconcile existing leads' statuses
    if getattr(seq, "sequence_type", "standard") == "personalized":
        await reconcile_personalized_status(db, campaign_id, background_tasks)

    # Recalculate queue so already-enrolled leads get slots for the new sequence
    cl_res = await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
    cl_ids = [r[0] for r in cl_res.all()]
    if cl_ids:
        await db.commit()
        from app.routers.schedule import enqueue_campaign_recalculate

        await enqueue_campaign_recalculate(campaign_id, background_tasks)
    # Re-query with variants eagerly loaded
    result2 = await db.execute(
        select(Sequence).options(selectinload(Sequence.variants)).where(Sequence.id == seq.id)
    )
    await db.commit()
    return result2.scalar_one()


@router.patch("/{campaign_id}/sequences/{sequence_id}", response_model=SequenceResponse)
async def update_sequence(
    campaign_id: int,
    sequence_id: int,
    data: SequenceUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Sequence).where(
            Sequence.id == sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    seq = result.scalar_one_or_none()
    if not seq:
        raise HTTPException(404, "Sequence not found")
    camp_owner_id = await db.scalar(select(Campaign.owner_id).where(Campaign.id == campaign_id))
    if data.subject is not None:
        seq.subject = data.subject
    if data.body is not None:
        seq.body = data.body
    if 'is_html' in data.model_fields_set:
        seq.is_html = data.is_html
    if 'preview_text' in data.model_fields_set:
        seq.preview_text = data.preview_text
    await _apply_sequence_studio_fields(db, seq, data, camp_owner_id, is_create=False)
    if data.sequence_type is not None:
        old_type = seq.sequence_type
        seq.sequence_type = data.sequence_type
        if data.sequence_type != old_type:
            await reconcile_personalized_status(db, campaign_id, background_tasks)
    if data.fallback_subject is not None:
        seq.fallback_subject = data.fallback_subject
    if data.fallback_body is not None:
        seq.fallback_body = data.fallback_body
    if data.wait_days_after_previous is not None:
        seq.wait_days_after_previous = data.wait_days_after_previous
    camp_obj = await db.scalar(select(Campaign).where(Campaign.id == campaign_id))
    if camp_obj is not None:
        from app.campaign_approval import invalidate_campaign_approval

        invalidate_campaign_approval(camp_obj)
    if data.wait_days_after_previous is not None or camp_obj is not None:
        await db.flush()
        cl_res = await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
        cl_ids = [r[0] for r in cl_res.all()]
        if cl_ids:
            await db.commit()
            from app.routers.schedule import enqueue_global_recalculate

            await enqueue_global_recalculate(background_tasks)
    await db.flush()
    # Re-query with variants eagerly loaded to avoid lazy-load MissingGreenlet error
    result2 = await db.execute(
        select(Sequence).options(selectinload(Sequence.variants)).where(Sequence.id == seq.id)
    )
    await db.commit()
    return result2.scalar_one()


@router.delete("/{campaign_id}/sequences/{sequence_id}")
async def delete_sequence(
    campaign_id: int,
    sequence_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Sequence).where(
            Sequence.id == sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    seq = result.scalar_one_or_none()
    if not seq:
        raise HTTPException(404, "Sequence not found")
    deleted_position = seq.position
    was_personalized = getattr(seq, "sequence_type", "standard") == "personalized"
    await db.delete(seq)
    await db.flush()
    # Re-number remaining sequences to close the gap
    remaining = await db.execute(
        select(Sequence)
        .where(Sequence.campaign_id == campaign_id, Sequence.position > deleted_position)
        .order_by(Sequence.position)
    )
    for s in remaining.scalars().all():
        s.position -= 1
    await db.flush()
    # If we deleted a personalized sequence, reconcile leads' statuses
    if was_personalized:
        await reconcile_personalized_status(db, campaign_id, background_tasks)
    camp_obj = await db.scalar(select(Campaign).where(Campaign.id == campaign_id))
    if camp_obj is not None:
        from app.campaign_approval import invalidate_campaign_approval

        invalidate_campaign_approval(camp_obj)
    cl_res = await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
    cl_ids = [r[0] for r in cl_res.all()]
    if cl_ids:
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate

        await enqueue_global_recalculate(background_tasks)
    return {"ok": True}


# ---- Sequence Variants (A/B testing) ----

@router.get(
    "/{campaign_id}/sequences/{sequence_id}/variants",
    response_model=list[SequenceVariantResponse],
)
async def list_variants(
    campaign_id: int,
    sequence_id: int,
    db: AsyncSession = Depends(get_db),
):
    """List all A/B variants for a sequence step."""
    seq = await _get_sequence_or_404(campaign_id, sequence_id, db)
    if getattr(seq, "sequence_type", "standard") == "personalized":
        return []
    result = await db.execute(
        select(SequenceVariant)
        .where(SequenceVariant.sequence_id == seq.id)
        .order_by(SequenceVariant.id)
    )
    return result.scalars().all()


@router.post(
    "/{campaign_id}/sequences/{sequence_id}/variants",
    response_model=SequenceVariantResponse,
    status_code=201,
)
async def create_variant(
    campaign_id: int,
    sequence_id: int,
    data: SequenceVariantCreate,
    db: AsyncSession = Depends(get_db),
):
    """Create a new A/B variant for a sequence step."""
    seq = await _get_sequence_or_404(campaign_id, sequence_id, db)
    if getattr(seq, "sequence_type", "standard") == "personalized":
        raise HTTPException(400, "A/B variants are not supported for personalized sequences")
    variant = SequenceVariant(
        sequence_id=seq.id,
        label=data.label or "",
        subject=data.subject,
        body=data.body,
        is_html=data.is_html,
        preview_text=data.preview_text,
        enabled=data.enabled,
    )
    db.add(variant)
    await db.flush()
    await db.refresh(variant)
    log.info("create_variant: sequence=%s variant=%s label=%r", seq.id, variant.id, variant.label)
    return variant


@router.patch(
    "/{campaign_id}/sequences/{sequence_id}/variants/{variant_id}",
    response_model=SequenceVariantResponse,
)
async def update_variant(
    campaign_id: int,
    sequence_id: int,
    variant_id: int,
    data: SequenceVariantUpdate,
    db: AsyncSession = Depends(get_db),
):
    """Update an A/B variant (partial update)."""
    seq = await _get_sequence_or_404(campaign_id, sequence_id, db)
    if getattr(seq, "sequence_type", "standard") == "personalized":
        raise HTTPException(400, "A/B variants are not supported for personalized sequences")
    result = await db.execute(
        select(SequenceVariant).where(
            SequenceVariant.id == variant_id,
            SequenceVariant.sequence_id == seq.id,
        )
    )
    variant = result.scalar_one_or_none()
    if not variant:
        raise HTTPException(404, "Variant not found")
    if data.label is not None:
        variant.label = data.label
    if data.subject is not None:
        variant.subject = data.subject
    if data.body is not None:
        variant.body = data.body
    if 'is_html' in data.model_fields_set:
        variant.is_html = data.is_html
    if 'preview_text' in data.model_fields_set:
        variant.preview_text = data.preview_text
    if data.enabled is not None:
        variant.enabled = data.enabled
    await db.flush()
    await db.refresh(variant)
    return variant


@router.delete("/{campaign_id}/sequences/{sequence_id}/variants/{variant_id}")
async def delete_variant(
    campaign_id: int,
    sequence_id: int,
    variant_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Delete an A/B variant."""
    seq = await _get_sequence_or_404(campaign_id, sequence_id, db)
    if getattr(seq, "sequence_type", "standard") == "personalized":
        raise HTTPException(400, "A/B variants are not supported for personalized sequences")
    result = await db.execute(
        select(SequenceVariant).where(
            SequenceVariant.id == variant_id,
            SequenceVariant.sequence_id == seq.id,
        )
    )
    variant = result.scalar_one_or_none()
    if not variant:
        raise HTTPException(404, "Variant not found")
    await db.delete(variant)
    await db.flush()
    return {"ok": True}


async def _get_sequence_or_404(campaign_id: int, sequence_id: int, db: AsyncSession) -> Sequence:
    result = await db.execute(
        select(Sequence).where(
            Sequence.id == sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    seq = result.scalar_one_or_none()
    if not seq:
        raise HTTPException(404, "Sequence not found")
    return seq


# ---- Enrolled leads and queue ----
@router.get("/{campaign_id}/leads")
async def list_campaign_leads(campaign_id: int, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(CampaignLead, Lead)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .where(CampaignLead.campaign_id == campaign_id)
        .order_by(CampaignLead.enrolled_at.desc())
    )
    rows = result.all()
    lead_ids = [lead.id for _cl, lead in rows]

    last_sent_map: dict[int, int] = {}
    opened_set: set[int] = set()
    clicked_set: set[int] = set()
    replied_set: set[int] = set()

    if lead_ids:
        last_sent_result = await db.execute(
            select(EmailLog.lead_id, func.max(EmailLog.sequence_index).label("last_index"))
            .where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
            )
            .group_by(EmailLog.lead_id)
        )
        last_sent_map = {r.lead_id: r.last_index for r in last_sent_result.all()}

        # leads that opened at least one email in this campaign
        opened_result = await db.execute(
            select(EmailLog.lead_id)
            .where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
                EmailLog.opened == True,
            )
            .distinct()
        )
        opened_set = {r[0] for r in opened_result.all()}

        # leads that clicked at least one link in this campaign
        clicked_result = await db.execute(
            select(EmailLog.lead_id)
            .where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
                EmailLog.clicked == True,
            )
            .distinct()
        )
        clicked_set = {r[0] for r in clicked_result.all()}

        # leads that sent a genuine human reply in this campaign
        replied_result = await db.execute(
            select(LeadReply.lead_id)
            .join(
                CampaignLead,
                (LeadReply.lead_id == CampaignLead.lead_id)
                & (LeadReply.campaign_id == CampaignLead.campaign_id),
            )
            .where(
                LeadReply.campaign_id == campaign_id,
                LeadReply.lead_id.in_(lead_ids),
                or_(
                    LeadReply.classification.is_(None),
                    LeadReply.classification == "HUMAN_REPLY",
                ),
                or_(
                    CampaignLead.enrollment_status.is_(None),
                    CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
                ),
                or_(
                    CampaignLead.interest_status.is_(None),
                    CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
                ),
            )
            .distinct()
        )
        replied_set = {r[0] for r in replied_result.all()}

    seq_count_result = await db.execute(
        select(func.count(Sequence.id)).where(Sequence.campaign_id == campaign_id)
    )
    total_sequences = seq_count_result.scalar() or 0

    # Personalized sequence info
    personalized_seq_result = await db.execute(
        select(Sequence.id, Sequence.position)
        .where(Sequence.campaign_id == campaign_id, Sequence.sequence_type == "personalized")
        .order_by(Sequence.position)
    )
    personalized_sequences = list(personalized_seq_result.all())
    personalized_seq_ids = [s.id for s in personalized_sequences]

    # Fetch all custom email overrides for these leads' campaign_leads
    cl_ids = [cl.id for cl, _lead in rows]
    override_map: dict[int, set[int]] = {}  # campaign_lead_id -> set of sequence_ids with overrides
    override_details: dict[int, dict[int, dict]] = {}  # cl_id -> seq_id -> {subject, body, is_html}
    if personalized_seq_ids and cl_ids:
        ov_result = await db.execute(
            select(CustomEmailOverride).where(CustomEmailOverride.campaign_lead_id.in_(cl_ids))
        )
        for ov in ov_result.scalars().all():
            override_map.setdefault(ov.campaign_lead_id, set()).add(ov.sequence_id)
            override_details.setdefault(ov.campaign_lead_id, {})[ov.sequence_id] = {
                "subject": ov.subject,
                "body": ov.body,
                "is_html": ov.is_html,
            }

    # Already-sent tracking per lead per sequence position
    sent_positions: dict[int, set[int]] = {}  # lead_id -> set of sequence_positions already sent
    if lead_ids:
        sent_result = await db.execute(
            select(EmailLog.lead_id, EmailLog.sequence_index)
            .where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
            )
            .distinct()
        )
        for lead_id, seq_idx in sent_result.all():
            sent_positions.setdefault(lead_id, set()).add(seq_idx)

    inbox_pairs = {(lead.id, campaign_id) for _cl, lead in rows}
    inbox_by_lead = await from_inbox_email_by_lead_campaign(db, inbox_pairs)
    interactions_map = await _fetch_lead_interactions_batch(db, lead_ids) if lead_ids else {}

    def stage_label(lead_id: int) -> str:
        last_index = last_sent_map.get(lead_id, -1)
        if total_sequences == 0:
            return "—"
        next_step = last_index + 1
        if next_step >= total_sequences:
            return "Complete"
        return f"Step {next_step + 1}"

    def custom_email_status_for_cl(cl_id: int, lead_id: int, enrollment_status: str | None) -> dict:
        if not personalized_sequences:
            return {"needs_custom_email": False, "personalized": []}
        written = override_map.get(cl_id, set())
        sent_for_lead = sent_positions.get(lead_id, set())
        statuses = []
        all_written = True
        for sid, spos in personalized_sequences:
            already_sent = spos in sent_for_lead
            is_written = sid in written or already_sent
            details = override_details.get(cl_id, {}).get(sid, {})
            statuses.append({
                "sequence_id": sid,
                "sequence_position": spos,
                "subject": details.get("subject"),
                "written": is_written,
                "already_sent": already_sent,
            })
            if not is_written:
                all_written = False

        terminal = (enrollment_status or "").lower() in (
            "completed",
            "bounced",
            "unsubscribed",
            "wrong_person",
        )
        return {
            "needs_custom_email": False if terminal else not all_written,
            "personalized": statuses,
        }

    return [
        {
            "campaign_lead_id": cl.id,
            "lead_id": lead.id,
            "email": lead.email,
            "name": lead.name,
            "status": getattr(cl, "enrollment_status", None) or "active",
            "interest": cl.interest_status,
            "custom_data": lead.custom_data or {},
            "enrolled_at": cl.enrolled_at.isoformat(),
            "stage": stage_label(lead.id),
            "opened": lead.id in opened_set,
            "clicked": lead.id in clicked_set,
            "replied": lead.id in replied_set,
            "sending_paused": cl.sending_paused,
            "email_verification_status": lead.email_verification_status,
            "provider": lead.provider,
            "from_inbox_email": inbox_by_lead.get((lead.id, campaign_id)),
            "interactions": interactions_map.get(lead.id, []),
            **custom_email_status_for_cl(cl.id, lead.id, cl.enrollment_status),
        }
        for cl, lead in rows
    ]


def _campaign_lead_search_filter(search: str = ""):
    search = (search or "").strip()
    if not search:
        return None

    pattern = f"%{search}%"
    return or_(
        Lead.email.ilike(pattern),
        Lead.name.ilike(pattern),
        cast(Lead.custom_data["company"], String).ilike(pattern),
        cast(Lead.custom_data["domain"], String).ilike(pattern),
    )


async def _get_campaign_lead_page(
    campaign_id: int,
    page: int,
    page_size: int,
    db: AsyncSession,
    search: str = "",
):
    offset = (page - 1) * page_size

    search_filter = _campaign_lead_search_filter(search)

    base_filter = [CampaignLead.campaign_id == campaign_id]
    if search_filter is not None:
        base_filter.append(search_filter)

    total_stmt = select(func.count(CampaignLead.id))
    if search_filter is not None:
        total_stmt = total_stmt.join(Lead, CampaignLead.lead_id == Lead.id)
    total_result = await db.execute(total_stmt.where(*base_filter))
    total = total_result.scalar() or 0

    result = await db.execute(
        select(CampaignLead, Lead)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .where(*base_filter)
        .order_by(
            CampaignLead.enrolled_at.desc(),
            CampaignLead.id.desc(),
        )
        .offset(offset)
        .limit(page_size)
    )
    return result.all(), total


@router.get("/{campaign_id}/leads/page")
async def list_campaign_leads_page(
    campaign_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    search: str = Query("", max_length=255),
    db: AsyncSession = Depends(get_db),
):
    rows, total = await _get_campaign_lead_page(
        campaign_id,
        page,
        page_size,
        db,
        search=search,
    )
    lead_ids = [lead.id for _cl, lead in rows]
    cl_ids = [cl.id for cl, _lead in rows]

    last_sent_map: dict[int, int] = {}
    opened_set: set[int] = set()
    clicked_set: set[int] = set()
    replied_set: set[int] = set()

    if lead_ids:
        r = await db.execute(
            select(EmailLog.lead_id, func.max(EmailLog.sequence_index).label("last_index"))
            .where(EmailLog.campaign_id == campaign_id, EmailLog.lead_id.in_(lead_ids))
            .group_by(EmailLog.lead_id)
        )
        last_sent_map = {x.lead_id: x.last_index for x in r.all()}

        r = await db.execute(
            select(EmailLog.lead_id).where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
                EmailLog.opened == True,
            ).distinct()
        )
        opened_set = {x[0] for x in r.all()}

        r = await db.execute(
            select(EmailLog.lead_id).where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
                EmailLog.clicked == True,
            ).distinct()
        )
        clicked_set = {x[0] for x in r.all()}

        r = await db.execute(
            select(LeadReply.lead_id).where(
                LeadReply.campaign_id == campaign_id,
                LeadReply.lead_id.in_(lead_ids),
            ).distinct()
        )
        replied_set = {x[0] for x in r.all()}

    r = await db.execute(select(func.count(Sequence.id)).where(Sequence.campaign_id == campaign_id))
    total_sequences = r.scalar() or 0

    r = await db.execute(
        select(Sequence.id, Sequence.position)
        .where(Sequence.campaign_id == campaign_id, Sequence.sequence_type == "personalized")
        .order_by(Sequence.position)
    )
    personalized_sequences = list(r.all())
    personalized_seq_ids = [x.id for x in personalized_sequences]

    override_map: dict[int, set[int]] = {}
    override_details: dict[int, dict[int, dict]] = {}
    if personalized_seq_ids and cl_ids:
        r = await db.execute(
            select(CustomEmailOverride).where(CustomEmailOverride.campaign_lead_id.in_(cl_ids))
        )
        for ov in r.scalars().all():
            override_map.setdefault(ov.campaign_lead_id, set()).add(ov.sequence_id)
            override_details.setdefault(ov.campaign_lead_id, {})[ov.sequence_id] = {
                "subject": ov.subject,
                "body": ov.body,
                "is_html": ov.is_html,
            }

    sent_positions: dict[int, set[int]] = {}
    if lead_ids:
        r = await db.execute(
            select(EmailLog.lead_id, EmailLog.sequence_index)
            .where(
                EmailLog.campaign_id == campaign_id,
                EmailLog.lead_id.in_(lead_ids),
            ).distinct()
        )
        for lead_id, seq_idx in r.all():
            sent_positions.setdefault(lead_id, set()).add(seq_idx)

    inbox_pairs = {(lead.id, campaign_id) for _cl, lead in rows}
    inbox_by_lead = await from_inbox_email_by_lead_campaign(db, inbox_pairs)
    interactions_map = await _fetch_lead_interactions_batch(db, lead_ids) if lead_ids else {}

    def stage_label(lead_id: int) -> str:
        last_index = last_sent_map.get(lead_id, -1)
        if total_sequences == 0:
            return "—"
        next_step = last_index + 1
        if next_step >= total_sequences:
            return "Complete"
        return f"Step {next_step + 1}"

    def custom_email_status_for_cl(cl_id: int, lead_id: int, enrollment_status: str | None) -> dict:
        if not personalized_sequences:
            return {"needs_custom_email": False, "personalized": []}
        written = override_map.get(cl_id, set())
        sent_for_lead = sent_positions.get(lead_id, set())
        statuses = []
        all_written = True
        for sid, spos in personalized_sequences:
            already_sent = spos in sent_for_lead
            is_written = sid in written or already_sent
            details = override_details.get(cl_id, {}).get(sid, {})
            statuses.append({
                "sequence_id": sid,
                "sequence_position": spos,
                "subject": details.get("subject"),
                "written": is_written,
                "already_sent": already_sent,
            })
            if not is_written:
                all_written = False
        terminal = (enrollment_status or "").lower() in (
            "completed", "bounced", "unsubscribed", "wrong_person"
        )
        return {
            "needs_custom_email": False if terminal else not all_written,
            "personalized": statuses,
        }

    items = [
        {
            "campaign_lead_id": cl.id,
            "lead_id": lead.id,
            "email": lead.email,
            "name": lead.name,
            "status": getattr(cl, "enrollment_status", None) or "active",
            "interest": cl.interest_status,
            "custom_data": lead.custom_data or {},
            "enrolled_at": cl.enrolled_at.isoformat() if cl.enrolled_at else None,
            "stage": stage_label(lead.id),
            "opened": lead.id in opened_set,
            "clicked": lead.id in clicked_set,
            "replied": lead.id in replied_set,
            "sending_paused": cl.sending_paused,
            "email_verification_status": lead.email_verification_status,
            "provider": lead.provider,
            "from_inbox_email": inbox_by_lead.get((lead.id, campaign_id)),
            "interactions": interactions_map.get(lead.id, []),
            **custom_email_status_for_cl(cl.id, lead.id, cl.enrollment_status),
        }
        for cl, lead in rows
    ]

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@router.patch("/{campaign_id}/leads/{lead_id}")
async def patch_campaign_lead(
    campaign_id: int,
    lead_id: int,
    payload: CampaignLeadEnrollmentPatch,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Update enrollment status, interest, and/or sending_paused for this campaign."""
    result = await db.execute(
        select(CampaignLead).where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.lead_id == lead_id,
        )
    )
    cl = result.scalar_one_or_none()
    if not cl:
        raise HTTPException(404, "Campaign-lead enrolment not found")

    if payload.status is not None:
        st = (payload.status or "").strip().lower()
        if st not in ENROLLMENT_STATUSES:
            raise HTTPException(
                400,
                f"status must be one of: {', '.join(sorted(ENROLLMENT_STATUSES))}",
            )
        cl.enrollment_status = st

    if payload.interest is not None:
        raw = payload.interest
        if isinstance(raw, str) and raw.strip() == "":
            cl.interest_status = None
        else:
            norm = normalize_interest(str(raw) if raw is not None else "")
            if norm is None and raw not in (None, "", "null"):
                raise HTTPException(
                    400,
                    f"interest must be one of: {', '.join(sorted(LEAD_INTERESTS))} or empty to clear",
                )
            cl.interest_status = norm

    if payload.sending_paused is not None:
        cl.sending_paused = payload.sending_paused

    await db.flush()
    # Schedule must mirror what the send job will deliver.
    await db.commit()
    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)
    return {
        "ok": True,
        "status": cl.enrollment_status,
        "interest": cl.interest_status,
        "sending_paused": cl.sending_paused,
    }


# ── Personalized sequence reconciliation ─────────────────────────────────
async def reconcile_personalized_status(
    db: AsyncSession,
    campaign_id: int,
    background_tasks: BackgroundTasks | None = None,
    campaign_leads: list[CampaignLead] | None = None,
) -> dict:
    """Re-evaluate enrollment status for leads based on personalized sequence requirements.

    For each CampaignLead, checks which personalized sequences are:
      - already_sent  (EmailLog exists at that position for this lead)
      - has_override  (CustomEmailOverride row exists)
      - needs_writing (neither sent nor overridden)

    Leads with pending personalized work are set to ``needs_custom_email``.
    Leads whose pending work is done are set to ``active``.
    Terminal statuses (bounced, unsubscribed, wrong_person, completed) are left alone.

    Idempotent — safe to call multiple times.
    """
    await db.flush()  # Ensure pending changes visible to queries
    pers_seq_result = await db.execute(
        select(Sequence.id, Sequence.position)
        .where(
            Sequence.campaign_id == campaign_id,
            Sequence.sequence_type == "personalized",
        )
        .order_by(Sequence.position)
    )
    personalized_seqs = list(pers_seq_result.all())

    if campaign_leads is None:
        cl_result = await db.execute(
            select(CampaignLead).where(CampaignLead.campaign_id == campaign_id)
        )
        campaign_leads = list(cl_result.scalars().all())

    if not campaign_leads:
        return {
            "ok": True,
            "transitioned_to_needs_custom_email": 0,
            "transitioned_to_active": 0,
            "total_checked": 0,
        }

    # Fetch campaign to check mode
    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = camp_result.scalar_one_or_none()
    campaign_mode = getattr(campaign, 'custom_sequence_mode', 'wait_for_all') if campaign else 'wait_for_all'
    is_asap = campaign_mode == "asap"

    if not personalized_seqs:
        # No personalized sequences — move any stuck needs_custom_email leads back to active
        to_active = 0
        for cl in campaign_leads:
            if cl.enrollment_status == "needs_custom_email":
                cl.enrollment_status = "active"
                to_active += 1
        if to_active > 0:
            await db.flush()
            await db.commit()
            if background_tasks is not None:
                from app.routers.schedule import enqueue_global_recalculate
                await enqueue_global_recalculate(background_tasks)
                log.info(
                    "reconcile_personalized: campaign=%s no personalized seqs → %d → active",
                    campaign_id, to_active,
                )
        return {
            "ok": True,
            "transitioned_to_needs_custom_email": 0,
            "transitioned_to_active": to_active,
            "total_checked": len(campaign_leads),
        }

    # Gather bulk data
    lead_ids = [cl.lead_id for cl in campaign_leads]
    cl_ids = [cl.id for cl in campaign_leads]
    pers_seq_ids = {s.id for s in personalized_seqs}

    # Already-sent positions per lead
    sent_result = await db.execute(
        select(EmailLog.lead_id, EmailLog.sequence_index)
        .where(
            EmailLog.campaign_id == campaign_id,
            EmailLog.lead_id.in_(lead_ids),
        )
        .distinct()
    )
    sent_map: dict[int, set[int]] = {}
    for lid, pos in sent_result.all():
        sent_map.setdefault(lid, set()).add(pos)

    # CustomEmailOverride rows per campaign_lead
    ov_result = await db.execute(
        select(CustomEmailOverride.campaign_lead_id, CustomEmailOverride.sequence_id)
        .where(
            CustomEmailOverride.campaign_lead_id.in_(cl_ids),
            CustomEmailOverride.sequence_id.in_(pers_seq_ids),
        )
    )
    override_map: dict[int, set[int]] = {}
    for clid, sid in ov_result.all():
        override_map.setdefault(clid, set()).add(sid)

    to_needs_custom = 0
    to_active = 0

    for cl in campaign_leads:
        current = cl.enrollment_status or "active"
        if current in ("bounced", "unsubscribed", "wrong_person", "completed"):
            continue

        lead_sent = sent_map.get(cl.lead_id, set())
        lead_overrides = override_map.get(cl.id, set())

        pending = 0
        for seq_id, seq_pos in personalized_seqs:
            if seq_pos not in lead_sent and seq_id not in lead_overrides:
                pending += 1

        if is_asap:
            # In ASAP mode, never block leads — transition any stuck ones back to active
            if current == "needs_custom_email":
                cl.enrollment_status = "active"
                to_active += 1
        else:
            # wait_for_all mode (default)
            if pending > 0:
                if current in ("active", "contacted"):
                    cl.enrollment_status = "needs_custom_email"
                    to_needs_custom += 1
            else:
                if current == "needs_custom_email":
                    cl.enrollment_status = "active"
                    to_active += 1

    await db.flush()
    if to_needs_custom > 0 or to_active > 0:
        await db.commit()
        if background_tasks is not None:
            from app.routers.schedule import enqueue_global_recalculate
            await enqueue_global_recalculate(background_tasks)
            log.info(
                "reconcile_personalized: campaign=%s mode=%s → needs_custom=%d → active=%d checked=%d",
                campaign_id, campaign_mode, to_needs_custom, to_active, len(campaign_leads),
            )

    return {
        "ok": True,
        "transitioned_to_needs_custom_email": to_needs_custom,
        "transitioned_to_active": to_active,
        "total_checked": len(campaign_leads),
    }


@router.post("/{campaign_id}/reconcile-personalized")
async def reconcile_personalized_endpoint(
    campaign_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Manually trigger personalized sequence reconciliation for a campaign.

    Re-evaluates every lead's enrollment status based on the current
    personalized sequences and any CustomEmailOverride rows.  Leads that
    still need custom content are set to ``needs_custom_email``; leads
    whose work is complete are returned to ``active``.
    """
    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    if not camp_result.scalar_one_or_none():
        raise HTTPException(404, "Campaign not found")
    return await reconcile_personalized_status(db, campaign_id, background_tasks)


@router.patch("/{campaign_id}/leads/{lead_id}/custom-email/{sequence_id}")
async def write_custom_email(
    campaign_id: int,
    lead_id: int,
    sequence_id: int,
    payload: CustomEmailWrite,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Write (or update) a custom email for a lead on a personalized sequence step.

    When all personalized sequences in the campaign have overrides for this
    lead, the enrollment status transitions from ``needs_custom_email`` to
    ``active`` and queue slots are created.
    """
    # Fetch campaign to check custom_sequence_mode
    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = camp_result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    # Validate sequence belongs to campaign and is personalized
    seq_result = await db.execute(
        select(Sequence).where(
            Sequence.id == sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    sequence = seq_result.scalar_one_or_none()
    if not sequence:
        raise HTTPException(404, "Sequence not found in this campaign")
    if getattr(sequence, "sequence_type", "standard") != "personalized":
        raise HTTPException(400, "Sequence is not a personalized sequence")

    # Find the campaign_lead
    cl_result = await db.execute(
        select(CampaignLead).where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.lead_id == lead_id,
        )
    )
    cl = cl_result.scalar_one_or_none()
    if not cl:
        raise HTTPException(404, "Lead not enrolled in this campaign")
    if cl.enrollment_status in ("completed", "bounced", "unsubscribed", "wrong_person"):
        raise HTTPException(400, f"Lead enrollment status is '{cl.enrollment_status}' — custom emails are not needed for terminal statuses")

    # Upsert the custom email override
    ov_result = await db.execute(
        select(CustomEmailOverride).where(
            CustomEmailOverride.campaign_lead_id == cl.id,
            CustomEmailOverride.sequence_id == sequence_id,
        )
    )
    override = ov_result.scalar_one_or_none()
    if override:
        override.subject = payload.subject
        override.body = payload.body
        override.is_html = payload.is_html
    else:
        override = CustomEmailOverride(
            campaign_lead_id=cl.id,
            sequence_id=sequence_id,
            subject=payload.subject,
            body=payload.body,
            is_html=payload.is_html,
        )
        db.add(override)
    await db.flush()

    # Check if all personalized sequences now have overrides
    pers_seq_result = await db.execute(
        select(func.count(Sequence.id))
        .where(
            Sequence.campaign_id == campaign_id,
            Sequence.sequence_type == "personalized",
        )
    )
    total_personalized = pers_seq_result.scalar() or 0

    ov_count_result = await db.execute(
        select(func.count(CustomEmailOverride.id))
        .where(
            CustomEmailOverride.campaign_lead_id == cl.id,
            CustomEmailOverride.sequence_id.in_(
                select(Sequence.id).where(
                    Sequence.campaign_id == campaign_id,
                    Sequence.sequence_type == "personalized",
                )
            ),
        )
    )
    written_count = ov_count_result.scalar() or 0

    lead_transitioned = False
    campaign_mode = getattr(campaign, 'custom_sequence_mode', 'wait_for_all')
    if total_personalized > 0 and written_count >= total_personalized:
        if cl.enrollment_status == "needs_custom_email":
            cl.enrollment_status = "active"
            lead_transitioned = True
            await db.flush()
            await db.commit()
            from app.routers.schedule import enqueue_global_recalculate
            await enqueue_global_recalculate(background_tasks)
            log.info(
                "write_custom_email: lead %s campaign %s all custom emails written → active; triggering recalc",
                lead_id, campaign_id,
            )
    elif campaign_mode == "asap" and cl.enrollment_status == "needs_custom_email":
        # In ASAP mode, transition lead to active as soon as the first custom email is written
        cl.enrollment_status = "active"
        lead_transitioned = True
        await db.flush()
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate
        await enqueue_global_recalculate(background_tasks)
        log.info(
            "write_custom_email: lead %s campaign %s ASAP mode — first custom email written → active; triggering recalc",
            lead_id, campaign_id,
        )
    elif campaign_mode == "asap":
        # Already active — still trigger recalc so the newly-written email gets scheduled
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate
        await enqueue_global_recalculate(background_tasks)
        log.info(
            "write_custom_email: lead %s campaign %s ASAP mode — new custom email written; triggering recalc",
            lead_id, campaign_id,
        )

    return {
        "ok": True,
        "sequence_id": sequence_id,
        "lead_id": lead_id,
        "subject": payload.subject,
        "lead_transitioned_to_active": lead_transitioned,
    }


class PreviewRequest(BaseModel):
    sequence_id: int
    lead_id: int | None = None
    variant_id: int | None = None
    inbox_id: int | None = None
    subject_override: str | None = None
    body_override: str | None = None
    is_html_override: bool | None = None
    preview_text_override: str | None = None
    template_id: int | None = None
    template_snapshot_json: dict | None = None
    signature_id: int | None = None
    signature_mode: str | None = None
    signature_snapshot_json: dict | None = None
    sample_overrides: dict | None = None
    use_sample: bool = False


@router.post("/{campaign_id}/preview")
async def preview_email(
    campaign_id: int,
    data: PreviewRequest,
    db: AsyncSession = Depends(get_db),
):
    """Render a sequence email for preview (with optional lead variable substitution)."""
    seq_result = await db.execute(
        select(Sequence).where(
            Sequence.id == data.sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    seq = seq_result.scalar_one_or_none()
    if not seq:
        raise HTTPException(404, "Sequence not found")

    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = camp_result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    preview_body = data.body_override if data.body_override is not None else (seq.body or "")
    preview_subject = data.subject_override if data.subject_override is not None else (seq.subject or "")
    preview_is_html = data.is_html_override if data.is_html_override is not None else bool(seq.is_html)
    preview_preheader = data.preview_text_override if data.preview_text_override is not None else (seq.preview_text or "")
    variant_label: str | None = None
    if data.variant_id is not None:
        from app.models import SequenceVariant
        var_result = await db.execute(
            select(SequenceVariant).where(
                SequenceVariant.id == data.variant_id,
                SequenceVariant.sequence_id == data.sequence_id,
            )
        )
        variant = var_result.scalar_one_or_none()
        if not variant:
            raise HTTPException(404, "Variant not found")
        preview_body = variant.body or ""
        preview_subject = variant.subject or seq.subject or ""
        preview_is_html = bool(variant.is_html) if variant.is_html is not None else bool(seq.is_html)
        preview_preheader = variant.preview_text or preview_preheader
        variant_label = variant.label or "Variant"

    from app.sender import RenderContext
    from app.studio_engine import (
        assemble_complete_email,
        build_studio_lead_data,
        render_signature_html,
        resolve_sequence_studio_payload,
    )

    inbox: Inbox | None = None
    if data.inbox_id is not None:
        inbox = await db.get(Inbox, data.inbox_id)
    if inbox is None:
        inbox = (
            await db.execute(
                select(Inbox)
                .join(CampaignInbox, Inbox.id == CampaignInbox.inbox_id)
                .where(CampaignInbox.campaign_id == campaign_id)
                .order_by(CampaignInbox.position, CampaignInbox.inbox_id)
                .limit(1)
            )
        ).scalar_one_or_none()

    lead: Lead | None = None
    if data.lead_id:
        lead = (await db.execute(select(Lead).where(Lead.id == data.lead_id))).scalar_one_or_none()

    preserve_ph = lead is None and not data.use_sample
    lead_data = build_studio_lead_data(
        lead,
        sender_name=(inbox.display_name if inbox else "") or "",
        sender_email=(inbox.email if inbox else "") or "",
        sample_overrides=data.sample_overrides,
        use_sample=data.use_sample and lead is None,
        preserve_placeholders=preserve_ph,
    )

    design_json, sig_data = await resolve_sequence_studio_payload(
        db,
        owner_id=campaign.owner_id,
        inbox_id=inbox.id if inbox else None,
        seq=seq,
        override_template_snapshot=data.template_snapshot_json,
        override_template_id=data.template_id,
        override_signature_mode=data.signature_mode,
        override_signature_id=data.signature_id,
        override_signature_snapshot=data.signature_snapshot_json,
    )
    if design_json is not None and data.is_html_override is None and seq.is_html is None:
        preview_is_html = True

    render_ctx = RenderContext()
    assembled = assemble_complete_email(
        subject=preview_subject,
        body=preview_body,
        is_html=preview_is_html,
        preview_text=preview_preheader,
        design_json=design_json,
        signature_data=sig_data,
        lead_data=lead_data,
        context=render_ctx,
        strict_missing=not preserve_ph,
        preserve_placeholders=preserve_ph,
    )
    rendered_subject = assembled["subject"]
    rendered_body = assembled["html_body"] if preview_is_html else assembled["text_body"]

    tracking_urls_note = None
    if preview_is_html and (campaign.track_clicks or campaign.track_opens):
        try:
            from app.settings_manager import settings as app_settings
            from app.tracking import inject_tracking_html
            tracking_base = (app_settings.tracking_base_url or "").rstrip("/")
            if tracking_base:
                rendered_body, _pairs = inject_tracking_html(
                    rendered_body,
                    email_log_id=0,
                    tracking_base=tracking_base,
                    track_opens=campaign.track_opens,
                    track_clicks=campaign.track_clicks,
                )
                tracking_urls_note = "Tracking URLs use placeholder log id=0 (preview only)"
        except Exception:
            pass

    sig_only_html, _ = render_signature_html(
        sig_data,
        lead_data=lead_data,
        strict_missing=not preserve_ph,
        preserve_placeholders=preserve_ph,
    )
    return {
        "subject": rendered_subject,
        "body": rendered_body,
        "text_body": assembled["text_body"],
        "is_html": preview_is_html,
        "has_signature": assembled["has_signature"],
        "signature_html": sig_only_html,
        "sequence_position": seq.position,
        "variant_label": variant_label,
        "tracking_note": tracking_urls_note,
    }


class TestEmailRequest(BaseModel):
    sequence_id: int
    lead_id: int | None = None
    to_email: str
    variant_id: int | None = None
    inbox_id: int | None = None
    subject_override: str | None = None
    body_override: str | None = None
    is_html_override: bool | None = None
    preview_text_override: str | None = None
    template_id: int | None = None
    template_snapshot_json: dict | None = None
    signature_id: int | None = None
    signature_mode: str | None = None
    signature_snapshot_json: dict | None = None
    sample_overrides: dict | None = None
    use_sample: bool = False


@router.post("/{campaign_id}/send-test")
async def send_test_email(
    campaign_id: int,
    data: TestEmailRequest,
    db: AsyncSession = Depends(get_db),
):
    """Send a rendered test email to the specified address using the campaign's inbox."""
    import asyncio

    seq_result = await db.execute(
        select(Sequence).where(
            Sequence.id == data.sequence_id,
            Sequence.campaign_id == campaign_id,
        )
    )
    seq = seq_result.scalar_one_or_none()
    if not seq:
        raise HTTPException(404, "Sequence not found")

    camp_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = camp_result.scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    inbox = None
    if data.inbox_id is not None:
        cand_inb = await db.get(Inbox, data.inbox_id)
        if cand_inb and (campaign.owner_id is None or cand_inb.owner_id == campaign.owner_id):
            inbox = cand_inb
    if inbox is None:
        inbox_res = await db.execute(
            select(Inbox)
            .join(CampaignInbox, Inbox.id == CampaignInbox.inbox_id)
            .where(CampaignInbox.campaign_id == campaign_id)
            .order_by(CampaignInbox.position, CampaignInbox.inbox_id)
            .limit(1)
        )
        inbox = inbox_res.scalar_one_or_none()
    if not inbox:
        raise HTTPException(400, "No inboxes configured for this campaign")

    send_body = data.body_override if data.body_override is not None else (seq.body or "")
    send_subject = data.subject_override if data.subject_override is not None else (seq.subject or "(no subject)")
    send_is_html = data.is_html_override if data.is_html_override is not None else bool(seq.is_html)
    send_preheader = data.preview_text_override if data.preview_text_override is not None else (seq.preview_text or "")
    if data.variant_id is not None:
        from app.models import SequenceVariant
        var_result = await db.execute(
            select(SequenceVariant).where(
                SequenceVariant.id == data.variant_id,
                SequenceVariant.sequence_id == data.sequence_id,
            )
        )
        variant = var_result.scalar_one_or_none()
        if variant:
            send_body = variant.body or ""
            send_subject = variant.subject or seq.subject or "(no subject)"
            send_is_html = bool(variant.is_html) if variant.is_html is not None else bool(seq.is_html)
            send_preheader = variant.preview_text or send_preheader

    from app.sender import RenderContext
    from app.studio_engine import (
        assemble_complete_email,
        build_studio_lead_data,
        resolve_sequence_studio_payload,
    )

    lead: Lead | None = None
    if data.lead_id:
        lead = (await db.execute(select(Lead).where(Lead.id == data.lead_id))).scalar_one_or_none()

    lead_data = build_studio_lead_data(
        lead,
        sender_name=inbox.display_name or "",
        sender_email=inbox.email or "",
        sample_overrides=data.sample_overrides,
        use_sample=bool(data.use_sample) and lead is None,
        preserve_placeholders=False,
    )
    if lead is None and not data.use_sample and not data.sample_overrides:
        lead_data.setdefault("name", "Test User")
        lead_data.setdefault("first_name", "Test")
        lead_data["email"] = data.to_email

    design_json, sig_data = await resolve_sequence_studio_payload(
        db,
        owner_id=campaign.owner_id,
        inbox_id=inbox.id,
        seq=seq,
        override_template_snapshot=data.template_snapshot_json,
        override_template_id=data.template_id,
        override_signature_mode=data.signature_mode,
        override_signature_id=data.signature_id,
        override_signature_snapshot=data.signature_snapshot_json,
    )
    if design_json is not None and data.is_html_override is None and seq.is_html is None:
        send_is_html = True

    render_ctx = RenderContext()
    assembled = assemble_complete_email(
        subject=send_subject,
        body=send_body,
        is_html=send_is_html,
        preview_text=send_preheader,
        design_json=design_json,
        signature_data=sig_data,
        lead_data=lead_data,
        context=render_ctx,
        strict_missing=True,
        preserve_placeholders=False,
    )
    rendered_subject = assembled["subject"]
    rendered_body = assembled["html_body"] if send_is_html else assembled["text_body"]

    # Load provider credentials keyed by inbox_id — the queue/send-job paths do
    # the same. GmailAccount/Office365Account have no ``email`` column, so the
    # old ``GmailAccount.email == inbox.email`` lookup raised AttributeError
    # (500) before Gmail was ever contacted.
    provider = getattr(inbox, "provider", "") or ""
    gmail_account = None
    office365_account = None
    if provider == "gmail":
        from app.models import GmailAccount
        ga_result = await db.execute(
            select(GmailAccount).where(GmailAccount.inbox_id == inbox.id)
        )
        gmail_account = ga_result.scalar_one_or_none()
    elif provider == "office365":
        from app.models import Office365Account
        oa_result = await db.execute(
            select(Office365Account).where(Office365Account.inbox_id == inbox.id)
        )
        office365_account = oa_result.scalar_one_or_none()

    # Get SMTP account if needed (otherwise send_email's SMTP branch
    # returns SendFailure — "No SMTP credentials provided" — and the
    # test email can never be sent from an SMTP inbox)
    smtp_account = None
    http_email_account = None
    if provider == "smtp":
        from app.models import SmtpAccount
        sa_result = await db.execute(
            select(SmtpAccount).where(SmtpAccount.inbox_id == inbox.id)
        )
        smtp_account = sa_result.scalar_one_or_none()
    elif provider == "http_api":
        from app.models import HttpEmailAccount
        ha_result = await db.execute(
            select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox.id)
        )
        http_email_account = ha_result.scalar_one_or_none()

    from app.sender import send_email

    result = await asyncio.get_event_loop().run_in_executor(
        None,
        lambda: send_email(
            to_email=data.to_email,
            subject=f"[TEST] {rendered_subject}",
            body=rendered_body,
            from_email=inbox.email or "",
            from_name=inbox.display_name or "",
            is_html=send_is_html,
            provider=provider or "resend",
            gmail_account=gmail_account,
            office365_account=office365_account,
            smtp_account=smtp_account,
            http_email_account=http_email_account,
        ),
    )

    if not result:
        detail_msg = getattr(result, "message", None)
        raise HTTPException(
            500,
            f"Failed to send test email: {detail_msg}" if detail_msg else "Failed to send test email — check inbox configuration",
        )

    log.info(
        "send_test_email: campaign=%s sequence=%s to=%s inbox=%s",
        campaign_id, data.sequence_id, data.to_email, inbox.email,
    )
    return {"ok": True, "message_id": result.message_id}


@router.post("/{campaign_id}/check-variables")
async def check_campaign_variables(
    campaign_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Inspect sequence templates/signatures against enrolled leads to warn about
    missing personalization fields before campaign launch.
    """
    from app.studio_engine import detect_missing_variables

    campaign = ensure_owner(
        (await db.execute(select(Campaign).where(Campaign.id == campaign_id))).scalar_one_or_none(),
        user,
        "Campaign not found",
    )
    seqs = (
        await db.execute(
            select(Sequence).where(Sequence.campaign_id == campaign.id).order_by(Sequence.position)
        )
    ).scalars().all()
    lead_rows = (
        await db.execute(
            select(Lead)
            .join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(CampaignLead.campaign_id == campaign.id, Lead.status == "active")
            .limit(500)
        )
    ).scalars().all()
    return detect_missing_variables(
        seqs,
        lead_rows,
        sender_name=user.full_name or user.username or "",
        sender_email=user.email or "",
    )


def _queue_row(slot: QueueSlot, lead: Lead, inbox: Inbox, tz: str | None) -> dict:
    return {
        "slot_id": slot.id,
        "scheduled_date": slot.scheduled_date.isoformat() + "Z",
        "position_in_day": slot.position_in_day,
        "sequence_index": slot.sequence_index,
        "inbox_id": slot.inbox_id,
        "inbox_email": inbox.email,
        "lead_email": lead.email,
        "lead_name": lead.name,
        "campaign_timezone": tz or "UTC",
    }


@router.get("/{campaign_id}/queue", response_model=None)
async def list_queue(
    campaign_id: int,
    page: int | None = None,
    page_size: int | None = None,
    lead_email: str = Query("", max_length=255),
    db: AsyncSession = Depends(get_db),
):
    """Queue slots for this campaign, oldest first.

    Without ``page``/``page_size``: a plain list, as in 2.7. With either:
    ``{items, total, page, page_size, has_more}``.
    """
    filters = [CampaignLead.campaign_id == campaign_id]
    if lead_email.strip():
        filters.append(Lead.email == lead_email.strip())

    base = (
        select(QueueSlot, Lead, Inbox)
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .join(Inbox, QueueSlot.inbox_id == Inbox.id)
        .where(*filters)
    )

    if page is None and page_size is None:
        result = await db.execute(
            base.order_by(QueueSlot.scheduled_date, QueueSlot.position_in_day)
        )
        rows = result.all()
        campaign = (
            await db.execute(select(Campaign).where(Campaign.id == campaign_id))
        ).scalar_one_or_none()
        tz = campaign.timezone if campaign else None
        return [_queue_row(slot, lead, inbox, tz) for slot, lead, inbox in rows]

    page = max(1, page or 1)
    page_size = min(max(1, page_size or 100), 500)
    count_stmt = (
        select(func.count(QueueSlot.id))
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .join(Inbox, QueueSlot.inbox_id == Inbox.id)
    )
    if lead_email.strip():
        count_stmt = count_stmt.join(Lead, CampaignLead.lead_id == Lead.id)
    total = (await db.execute(count_stmt.where(*filters))).scalar() or 0

    result = await db.execute(
        base.order_by(QueueSlot.scheduled_date, QueueSlot.position_in_day, QueueSlot.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    rows = result.all()
    campaign_res = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign = campaign_res.scalar_one_or_none()
    tz = campaign.timezone if campaign else None

    return {
        "items": [_queue_row(slot, lead, inbox, tz) for slot, lead, inbox in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@router.post("/{campaign_id}/recalculate-queue")
async def recalculate_campaign_queue(
    campaign_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Start a queue rebuild; clients reload the queue when it finishes."""
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    if campaign is None:
        raise HTTPException(404, "Campaign not found")

    if campaign.owner_id is not None:
        from app.billing import is_user_plan_expired

        owner_u = await db.get(User, campaign.owner_id)
        if owner_u is not None and is_user_plan_expired(owner_u):
            raise HTTPException(
                status_code=402,
                detail="Your sellGym plan has expired. Upgrade in Billing to rebuild campaign queues.",
            )
    from app.queue_logic import reopen_completed_leads_for_new_steps
    from app.routers.schedule import enqueue_campaign_recalculate

    reopened = await reopen_completed_leads_for_new_steps(db, campaign_id)
    if reopened:
        await db.commit()
    await enqueue_campaign_recalculate(campaign_id, background_tasks)
    log.info(
        "recalculate_campaign_queue: campaign_id=%s owner_id=%s reopened=%s",
        campaign_id,
        campaign.owner_id,
        reopened,
    )
    return {"queued": True, "reopened": reopened}


@router.get("/{campaign_id}/queue/summary")
async def queue_summary(campaign_id: int, db: AsyncSession = Depends(get_db)):
    """Aggregate queue shape: totals, per-day and per-inbox load, gaps."""
    day_expr = func.date(QueueSlot.scheduled_date)

    bounds = (
        await db.execute(
            select(func.min(QueueSlot.scheduled_date), func.max(QueueSlot.scheduled_date))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == campaign_id)
        )
    ).one()
    per_day = (
        await db.execute(
            select(day_expr.label("day"), func.count().label("count"))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == campaign_id)
            .group_by(day_expr)
            .order_by(day_expr)
        )
    ).all()
    per_inbox = (
        await db.execute(
            select(Inbox.id, Inbox.email, func.count().label("count"))
            .select_from(QueueSlot)
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .join(Inbox, QueueSlot.inbox_id == Inbox.id)
            .where(CampaignLead.campaign_id == campaign_id)
            .group_by(Inbox.id, Inbox.email)
            .order_by(func.count().desc())
        )
    ).all()

    # A lead is incomplete when its earliest pending slot is later than the
    # step that follows its last sent one (i.e. the first email was skipped).
    sent_last = (
        select(
            EmailLog.lead_id.label("lead_id"),
            func.max(EmailLog.sequence_index).label("last_index"),
        )
        .where(EmailLog.campaign_id == campaign_id)
        .group_by(EmailLog.lead_id)
        .subquery()
    )
    slot_first = (
        select(
            QueueSlot.campaign_lead_id.label("cl_id"),
            func.min(QueueSlot.sequence_index).label("first_index"),
        )
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .where(CampaignLead.campaign_id == campaign_id)
        .group_by(QueueSlot.campaign_lead_id)
        .subquery()
    )
    incomplete_leads = (
        await db.execute(
            select(func.count())
            .select_from(slot_first)
            .join(CampaignLead, CampaignLead.id == slot_first.c.cl_id)
            .outerjoin(sent_last, sent_last.c.lead_id == CampaignLead.lead_id)
            .where(
                slot_first.c.first_index
                > func.coalesce(sent_last.c.last_index, -1) + 1
            )
        )
    ).scalar() or 0
    total_leads = (
        await db.execute(
            select(func.count(CampaignLead.id)).where(
                CampaignLead.campaign_id == campaign_id
            )
        )
    ).scalar() or 0

    def _date_str(value):
        if value is None:
            return None
        if hasattr(value, "date") and callable(value.date):
            return value.date().isoformat()
        return str(value)

    return {
        "total_slots": sum(int(r.count) for r in per_day),
        "first_scheduled_date": _date_str(bounds[0]),
        "last_scheduled_date": _date_str(bounds[1]),
        "slots_per_day": [
            {"date": _date_str(r.day), "count": int(r.count)} for r in per_day
        ],
        "slots_per_inbox": [
            {"inbox_id": r.id, "inbox_email": r.email, "count": int(r.count)}
            for r in per_inbox
        ],
        "incomplete_leads": int(incomplete_leads),
        "total_leads": int(total_leads),
    }





@router.get("/{campaign_id}/analytics/steps")
async def step_analytics(campaign_id: int, db: AsyncSession = Depends(get_db)):
    """Per-step (and per-variant) analytics for a campaign.

    Returns one entry per sequence step, each containing total counts plus
    a breakdown by variant (including the 'default' i.e. no-variant bucket).
    'opportunities' = leads that were sent the step AND are marked interested.
    """
    # Fetch all sequences with their variants
    seq_result = await db.execute(
        select(Sequence)
        .options(selectinload(Sequence.variants))
        .where(Sequence.campaign_id == campaign_id)
        .order_by(Sequence.position)
    )
    sequences = seq_result.scalars().all()

    # All email logs for this campaign (eager-load variant)
    log_result = await db.execute(
        select(EmailLog)
        .options(selectinload(EmailLog.variant))
        .where(EmailLog.campaign_id == campaign_id)
    )
    logs = log_result.scalars().all()

    # Interested leads for this campaign
    interested_result = await db.execute(
        select(CampaignLead.lead_id)
        .where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.interest_status == "interested",
        )
    )
    interested_lead_ids = {r[0] for r in interested_result.all()}

    # Replied lead IDs for this campaign (HUMAN_REPLY only)
    replied_result = await db.execute(
        select(LeadReply.lead_id)
        .join(
            CampaignLead,
            (LeadReply.lead_id == CampaignLead.lead_id)
            & (LeadReply.campaign_id == CampaignLead.campaign_id),
        )
        .where(
            LeadReply.campaign_id == campaign_id,
            or_(
                LeadReply.classification.is_(None),
                LeadReply.classification == "HUMAN_REPLY",
            ),
            or_(
                CampaignLead.enrollment_status.is_(None),
                CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
            ),
            or_(
                CampaignLead.interest_status.is_(None),
                CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
            ),
        )
        .distinct()
    )
    replied_lead_ids = {r[0] for r in replied_result.all()}

    # Build per-step metrics
    analytics = []
    for seq in sequences:
        step_logs = [el for el in logs if el.sequence_index == seq.position]

        # Build variant buckets:  key = variant_id (None for default)
        variant_map: dict = {}  # variant_id -> {label, enabled, sent, opens, clicks, replies, opportunities}

        # Populate "default" bucket
        variant_map[None] = {
            "variant_id": None,
            "variant_label": "Default",
            "sent": 0, "opens": 0, "clicks": 0, "replies": 0, "opportunities": 0,
            "enabled": True,
        }
        # Populate named variant buckets
        for v in seq.variants:
            variant_map[v.id] = {
                "variant_id": v.id,
                "variant_label": v.label or f"Variant {v.id}",
                "sent": 0, "opens": 0, "clicks": 0, "replies": 0, "opportunities": 0,
                "enabled": v.enabled,
            }

        for el in step_logs:
            vid = el.variant_id  # None or a variant id
            bucket = variant_map.get(vid)
            if bucket is None:
                # variant was deleted but logs remain — group under default
                bucket = variant_map[None]
            bucket["sent"] += 1
            if el.opened:
                bucket["opens"] += 1
            if el.clicked:
                bucket["clicks"] += 1
            if el.lead_id in replied_lead_ids:
                bucket["replies"] += 1
            if el.lead_id in interested_lead_ids:
                bucket["opportunities"] += 1

        total_sent = sum(b["sent"] for b in variant_map.values())
        total_opens = sum(b["opens"] for b in variant_map.values())
        total_clicks = sum(b["clicks"] for b in variant_map.values())
        total_replies = sum(b["replies"] for b in variant_map.values())
        total_opportunities = sum(b["opportunities"] for b in variant_map.values())

        analytics.append({
            "sequence_id": seq.id,
            "sequence_index": seq.position,
            "subject": seq.subject or "",
            "total_sent": total_sent,
            "total_opens": total_opens,
            "total_clicks": total_clicks,
            "total_replies": total_replies,
            "total_opportunities": total_opportunities,
            "variants": list(variant_map.values()),
        })

    return analytics


def _serialize_campaign_sent(el, lead, cl, inbox, replied_ids) -> dict:
    return {
        "log_id": el.id,
        "sent_date": el.sent_at.date().isoformat() if el.sent_at else None,
        "sent_at": (el.sent_at.isoformat() + "Z") if el.sent_at else None,
        "sequence_index": el.sequence_index,
        "subject": el.subject or "",
        "lead_id": el.lead_id,
        "lead_email": lead.email,
        "lead_name": lead.name or "",
        "lead_status": (getattr(cl, "enrollment_status", None) or "active") if cl else None,
        "interest": cl.interest_status if cl else None,
        "interest_status": cl.interest_status if cl else None,
        "opened": el.opened,
        "clicked": el.clicked,
        "replied": el.lead_id in replied_ids,
        "variant_id": el.variant_id,
        "variant_label": (el.variant.label if el.variant else None),
        "inbox_email": inbox.email if inbox else None,
    }


SentFilter = Literal[
    "all",
    "opened",
    "clicked",
    "replied",
    "interested",
    "not_opened",
    "bounced",
    "unsubscribed",
]


def _sent_filter_clause(campaign_id: int, sent_filter: str):
    """Server-side equivalent of the Sent Emails panel filters."""
    if sent_filter == "opened":
        return EmailLog.opened.is_(True)
    if sent_filter == "not_opened":
        return EmailLog.opened.isnot(True)
    if sent_filter == "clicked":
        return EmailLog.clicked.is_(True)
    if sent_filter == "replied":
        return (
            select(LeadReply.id)
            .where(
                LeadReply.campaign_id == campaign_id,
                LeadReply.lead_id == EmailLog.lead_id,
                or_(
                    LeadReply.classification.is_(None),
                    LeadReply.classification == "HUMAN_REPLY",
                ),
            )
            .correlate(EmailLog)
            .exists()
        )
    status = {
        "interested": ("interest_status", "interested"),
        "bounced": ("enrollment_status", "bounced"),
        "unsubscribed": ("enrollment_status", "unsubscribed"),
    }.get(sent_filter)
    if status:
        column, value = status
        return (
            select(CampaignLead.id)
            .where(
                CampaignLead.campaign_id == campaign_id,
                CampaignLead.lead_id == EmailLog.lead_id,
                getattr(CampaignLead, column) == value,
            )
            .correlate(EmailLog)
            .exists()
        )
    return None


async def _campaign_sent_rows(
    db: AsyncSession,
    campaign_id: int,
    lead_email: str = "",
    page: int | None = None,
    page_size: int = 100,
    sent_filter: str = "all",
):
    """Shared query for the sent-history endpoints."""
    filters = [EmailLog.campaign_id == campaign_id]
    if lead_email.strip():
        filters.append(Lead.email == lead_email.strip())
    filter_clause = _sent_filter_clause(campaign_id, sent_filter)
    if filter_clause is not None:
        filters.append(filter_clause)

    count_stmt = select(func.count(EmailLog.id)).where(*filters)
    if lead_email.strip():
        count_stmt = count_stmt.join(Lead, EmailLog.lead_id == Lead.id)
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = (
        select(EmailLog, Lead, CampaignLead, Inbox)
        .join(Lead, EmailLog.lead_id == Lead.id)
        .outerjoin(
            CampaignLead,
            (CampaignLead.lead_id == EmailLog.lead_id)
            & (CampaignLead.campaign_id == EmailLog.campaign_id),
        )
        .outerjoin(Inbox, EmailLog.inbox_id == Inbox.id)
        .options(selectinload(EmailLog.variant))
        .where(*filters)
        .order_by(EmailLog.sent_at.desc(), EmailLog.id.desc())
    )
    if page is not None:
        stmt = stmt.limit(page_size).offset((page - 1) * page_size)
    rows = (await db.execute(stmt)).all()

    page_lead_ids = {el.lead_id for el, _lead, _cl, _inbox in rows}
    replied_ids: set[int] = set()
    if page_lead_ids:
        replied_result = await db.execute(
            select(LeadReply.lead_id)
            .join(
                CampaignLead,
                (LeadReply.lead_id == CampaignLead.lead_id)
                & (LeadReply.campaign_id == CampaignLead.campaign_id),
            )
            .where(
                LeadReply.campaign_id == campaign_id,
                LeadReply.lead_id.in_(page_lead_ids),
                or_(
                    LeadReply.classification.is_(None),
                    LeadReply.classification == "HUMAN_REPLY",
                ),
                or_(
                    CampaignLead.enrollment_status.is_(None),
                    CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
                ),
                or_(
                    CampaignLead.interest_status.is_(None),
                    CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
                ),
            )
            .distinct()
        )
        replied_ids = {r[0] for r in replied_result.all()}
    items = [
        _serialize_campaign_sent(el, lead, cl, inbox, replied_ids)
        for el, lead, cl, inbox in rows
    ]
    return items, int(total)


@router.get("/{campaign_id}/sent/page")
async def list_sent_emails_page(
    campaign_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    lead_email: str = Query("", max_length=255),
    filter: SentFilter = Query("all"),
    db: AsyncSession = Depends(get_db),
):
    items, total = await _campaign_sent_rows(
        db,
        campaign_id,
        lead_email=lead_email,
        page=page,
        page_size=page_size,
        sent_filter=filter,
    )
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@router.get("/{campaign_id}/sent")
async def list_sent_emails(campaign_id: int, db: AsyncSession = Depends(get_db)):
    """Return sent email history for this campaign with full status details."""
    items, _total = await _campaign_sent_rows(db, campaign_id)
    return items



async def _resolve_campaign_lead_selection_ids(
    db: AsyncSession,
    campaign_id: int,
    body: LeadSelectionRequest,
) -> list[int]:
    """Resolve selected Lead IDs within one campaign only.

    Only the free-text ``q`` filter is reproduced server-side. The campaign
    Leads-tab filter bar (status / interest / opened / replied / clicked /
    verification, plus the virtual "needs custom email" status) is applied
    client-side to the current page, so it cannot be reproduced here — silently
    ignoring it would resolve a *wider* set than the user can see and remove
    leads they never selected. Fail closed instead.
    """
    if not body.all_selected:
        if not body.lead_ids:
            return []
        result = await db.execute(
            select(CampaignLead.lead_id).where(
                CampaignLead.campaign_id == campaign_id,
                CampaignLead.lead_id.in_(body.lead_ids),
            )
        )
        return list(dict.fromkeys(int(x) for x in result.scalars().all()))

    unsupported = [
        name
        for name, value in (
            ("status", body.filters.status),
            ("interest", body.filters.interest),
        )
        if (value or "").strip() and value.strip().lower() != "all"
    ]
    if body.filters.bad_only:
        unsupported.append("bad_only")
    if unsupported:
        raise HTTPException(
            400,
            "Campaign bulk-remove cannot apply these filters server-side: "
            + ", ".join(unsupported)
            + ". Narrow with the search box, or pass explicit lead_ids.",
        )

    stmt = (
        select(CampaignLead.lead_id)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .where(CampaignLead.campaign_id == campaign_id)
    )

    search_filter = _campaign_lead_search_filter(body.filters.q)
    if search_filter is not None:
        stmt = stmt.where(search_filter)

    if body.excluded_ids:
        stmt = stmt.where(~CampaignLead.lead_id.in_(body.excluded_ids))

    result = await db.execute(stmt)
    return list(dict.fromkeys(int(x) for x in result.scalars().all()))


@router.post("/{campaign_id}/leads/bulk-remove")
async def bulk_remove_leads_from_campaign(
    campaign_id: int,
    body: LeadSelectionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Remove selected leads from one campaign without deleting global Lead records."""
    lead_ids = await _resolve_campaign_lead_selection_ids(db, campaign_id, body)

    if not lead_ids:
        return {"ok": True, "removed": 0}

    result = await db.execute(
        select(CampaignLead.id).where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.lead_id.in_(lead_ids),
        )
    )
    campaign_lead_ids = [int(x) for x in result.scalars().all()]

    if not campaign_lead_ids:
        return {"ok": True, "removed": 0}

    await db.execute(
        delete(QueueSlot).where(
            QueueSlot.campaign_lead_id.in_(campaign_lead_ids)
        )
    )

    result = await db.execute(
        delete(CampaignLead).where(
            CampaignLead.id.in_(campaign_lead_ids)
        )
    )
    removed = result.rowcount or 0

    await db.commit()

    from app.routers.schedule import enqueue_global_recalculate
    await enqueue_global_recalculate(background_tasks)

    log.info(
        "bulk_remove_leads: campaign=%s removed=%s",
        campaign_id,
        removed,
    )

    return {"ok": True, "removed": removed}


@router.delete("/{campaign_id}/leads/{lead_id}")
async def remove_lead_from_campaign(
    campaign_id: int,
    lead_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Remove a lead from a campaign. Deletes enrollment and pending queue slots."""
    result = await db.execute(
        select(CampaignLead).where(
            CampaignLead.campaign_id == campaign_id,
            CampaignLead.lead_id == lead_id,
        )
    )
    cl = result.scalar_one_or_none()
    if not cl:
        raise HTTPException(404, "Lead not enrolled in this campaign")
    # Delete queue slots for this enrollment (cascade would handle it, but be explicit)
    await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id))
    await db.delete(cl)
    await db.flush()
    await db.commit()
    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)
    log.info("remove_lead: campaign=%s lead=%s", campaign_id, lead_id)
    return {"ok": True}


@router.post("/{campaign_id}/leads")
async def bulk_add_leads_to_campaign(
    campaign_id: int,
    leads_data: list[CampaignLeadAdd],
    skip_duplicates: bool = True,
    verify_emails: bool = False,
    confirm_only: bool = False,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Add one or more leads to a campaign.
    For each entry: find existing lead by email (or create), then enroll if not already enrolled.
    Queues slots for each newly enrolled lead using the bulk scheduler only
    (does not run a global recalculate). Eligibility matches the send job
    (verification, interest, enrollment, ``stop_on_reply``, etc.).    """
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign_obj = campaign_result.scalar_one_or_none()
    if not campaign_obj:
        raise HTTPException(404, "Campaign not found")
    match_provider = getattr(campaign_obj, "match_lead_provider", False)

    # Enforce active contact quota for newly created leads upfront
    candidate_emails = {
        entry.email.strip().lower()
        for entry in leads_data
        if entry.email and entry.email.strip()
    }
    if candidate_emails:
        lead_owner_id = campaign_obj.owner_id if campaign_obj.owner_id is not None else user.id
        owner_filter = (
            (Lead.owner_id == lead_owner_id) | (Lead.owner_id.is_(None))
            if user.role == "admin"
            else (Lead.owner_id == user.id)
        )
        existing_emails = set(
            (
                await db.execute(
                    select(Lead.email).where(Lead.email.in_(candidate_emails), owner_filter)
                )
            ).scalars().all()
        )
        new_leads_needed = len(candidate_emails - existing_emails)
        if new_leads_needed > 0:
            from app.billing import enforce_contact_quota

            await enforce_contact_quota(db, user, adding_count=new_leads_needed)

    # Check if this campaign has any personalized sequences
    has_personalized = False
    pers_seq_check = await db.execute(
        select(func.count(Sequence.id))
        .where(Sequence.campaign_id == campaign_id, Sequence.sequence_type == "personalized")
        .limit(1)
    )
    has_personalized = (pers_seq_check.scalar() or 0) > 0

    if not leads_data:
        raise HTTPException(400, "No leads provided")

    # Deduplicate within the batch — keep only the first occurrence of each email
    seen_emails: set[str] = set()
    deduped: list[CampaignLeadAdd] = []
    for entry in leads_data:
        norm = entry.email.strip().lower()
        if norm not in seen_emails:
            seen_emails.add(norm)
            deduped.append(entry)
    duplicates_in_batch = len(leads_data) - len(deduped)
    leads_data = deduped

    if confirm_only:
        from collections import defaultdict
        from app.email_provider import detect_provider_for_email

        valid_emails = []
        invalid_format: list[str] = []
        for entry in leads_data:
            email = entry.email.strip().lower()
            if not email or "@" not in email:
                invalid_format.append(entry.email or email)
            else:
                valid_emails.append(email)

        domain_cache: dict[str, str] = {}
        provider_counts: dict[str, int] = defaultdict(int)
        for email in valid_emails:
            domain = email.split("@")[-1].lower()
            if domain not in domain_cache:
                provider = await detect_provider_for_email(email)
                domain_cache[domain] = provider or "Unknown"
            provider_counts[domain_cache[domain]] += 1

        return {
            "preview": True,
            "total_valid": len(valid_emails),
            "providers": dict(sorted(provider_counts.items(), key=lambda x: -x[1])),
            "total_flagged": len(invalid_format) + duplicates_in_batch,
            "flagged": {
                "invalid_format": invalid_format,
                "duplicates_in_batch": duplicates_in_batch,
            },
        }

    results = []
    added = 0
    already_enrolled = 0
    errors = 0
    duplicate_leads: list[str] = []
    # Track new enrollments for bulk scheduling after provider detection
    new_enrollments: list[tuple[int, int, str, bool, bool]] = []  # cl.id, lead.id, email, has_prov, can_send

    for entry in leads_data:
        email = entry.email.strip().lower()
        if not email:
            results.append({"email": entry.email, "status": "error", "detail": "Empty email"})
            errors += 1
            continue

        try:
            # Find or create lead by email scoped to tenant owner
            lead_owner_id = campaign_obj.owner_id if campaign_obj.owner_id is not None else user.id
            lead_owner_filter = (
                (Lead.owner_id == lead_owner_id) | (Lead.owner_id.is_(None))
                if user.role == "admin"
                else (Lead.owner_id == user.id)
            )
            lead_result = await db.execute(
                select(Lead).where(Lead.email == email, lead_owner_filter)
            )
            lead = lead_result.scalars().first()
            if not lead:
                lead = Lead(
                    owner_id=lead_owner_id,
                    email=email,
                    name=entry.name or "",
                    custom_data=entry.custom_data or {},
                )
                db.add(lead)
                await db.flush()  # Assigns lead.id
                log.info("bulk_add_leads: created new lead id=%s", lead.id)
            else:
                # Update name/custom_data if supplied and lead has no existing values
                changed = False
                if entry.name and not lead.name:
                    lead.name = entry.name
                    changed = True
                if entry.custom_data and not lead.custom_data:
                    lead.custom_data = entry.custom_data
                    changed = True
                if changed:
                    await db.flush()

            # Check enrollment
            if skip_duplicates:
                # Global check: skip if enrolled in any campaign
                existing_any = await db.execute(
                    select(CampaignLead).where(CampaignLead.lead_id == lead.id)
                )
                if existing_any.scalars().first():
                    duplicate_leads.append(email)
                    results.append({"email": email, "status": "already_enrolled"})
                    already_enrolled += 1
                    continue
            else:
                # Only check this campaign to avoid a DB constraint violation
                existing_cl = await db.execute(
                    select(CampaignLead).where(
                        CampaignLead.campaign_id == campaign_id,
                        CampaignLead.lead_id == lead.id,
                    )
                )
                if existing_cl.scalars().first():
                    results.append({"email": email, "status": "already_enrolled"})
                    already_enrolled += 1
                    continue

            # Enroll — scheduling happens after all leads are enrolled (see below)
            cl = CampaignLead(campaign_id=campaign_id, lead_id=lead.id)
            db.add(cl)
            await db.flush()
            apply_campaign_lead_add_options(cl, lead, entry)
            campaign_mode = getattr(campaign_obj, 'custom_sequence_mode', 'wait_for_all')
            if has_personalized and (cl.enrollment_status or "active") == "active" and campaign_mode != "asap":
                cl.enrollment_status = "needs_custom_email"
            await db.flush()
            can_send = campaign_lead_may_receive_sends(cl, lead)
            new_enrollments.append((cl.id, lead.id, email, bool(lead.provider), can_send))
            results.append({"email": email, "status": "added", "lead_id": lead.id, "slots_created": 0})
            added += 1

        except Exception as exc:
            log.exception("bulk_add_leads: error processing email %s: %s", email, exc)
            results.append({"email": email, "status": "error", "detail": str(exc)})
            errors += 1

    # ── Detect providers then schedule all new enrollments ──────────────────
    if new_enrollments:
        replied_lead_ids: set[int] = set()
        if getattr(campaign_obj, "stop_on_reply", False):
            _lids = [e[1] for e in new_enrollments]
            _rep = await db.execute(
                select(LeadReply.lead_id)
                .join(
                    CampaignLead,
                    (LeadReply.lead_id == CampaignLead.lead_id)
                    & (LeadReply.campaign_id == CampaignLead.campaign_id),
                )
                .where(
                    LeadReply.campaign_id == campaign_id,
                    LeadReply.lead_id.in_(_lids),
                    or_(
                        LeadReply.classification.is_(None),
                        LeadReply.classification == "HUMAN_REPLY",
                    ),
                    or_(
                        CampaignLead.interest_status.is_(None),
                        CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
                    ),
                )
            )
            replied_lead_ids = {row[0] for row in _rep.all()}

        if match_provider:
            # Providers must be known before queue slot assignment so the correct
            # inbox type is selected (Google → Gmail, Office 365 → Office365).
            from app.email_provider import detect_provider_for_email
            needs_detection = [
                (cl_id, lead_id, email)
                for cl_id, lead_id, email, has_prov, _can in new_enrollments
                if not has_prov
            ]
            for _, lead_id, email in needs_detection:
                try:
                    provider = await detect_provider_for_email(email)
                    if provider:
                        lr = await db.execute(select(Lead).where(Lead.id == lead_id))
                        lead_obj = lr.scalar_one_or_none()
                        if lead_obj and lead_obj.provider != provider:
                            lead_obj.provider = provider
                            log.info("Provider detected for lead %s: %s", lead_id, provider)
                except Exception as exc:
                    log.debug("Provider detection failed for lead %s %s: %s", lead_id, email, exc)
            if needs_detection:
                await db.flush()

        # When email verification is requested, mark all newly added leads as
        # "pending" and defer scheduling until _run_background_verification
        # resolves them in batch (only valid leads get slots).
        added_lead_ids = [e[1] for e in new_enrollments]
        if verify_emails and added_lead_ids:
            from app.email_verification import PENDING as _VER_PENDING
            _pend_res = await db.execute(select(Lead).where(Lead.id.in_(added_lead_ids)))
            for _pl in _pend_res.scalars().all():
                _pl.email_verification_status = _VER_PENDING
            await db.flush()
            to_schedule_cl_ids: list[int] = []
        else:
            to_schedule_cl_ids = [
                e[0] for e in new_enrollments if e[4] and e[1] not in replied_lead_ids
            ]

        if to_schedule_cl_ids:
            await reserve_new_leads(db, to_schedule_cl_ids, campaign_id)

        # Count slots per lead and populate response
        new_cl_ids = [e[0] for e in new_enrollments]
        slot_counts_result = await db.execute(
            select(QueueSlot.campaign_lead_id, func.count(QueueSlot.id))
            .where(QueueSlot.campaign_lead_id.in_(new_cl_ids))
            .group_by(QueueSlot.campaign_lead_id)
        )
        slot_counts = {row[0]: row[1] for row in slot_counts_result.all()}
        cl_id_by_lead = {e[1]: e[0] for e in new_enrollments}
        for r in results:
            if r.get("status") == "added":
                cl_id = cl_id_by_lead.get(r["lead_id"])
                if cl_id:
                    r["slots_created"] = slot_counts.get(cl_id, 0)
                    log.info(
                        "bulk_add_leads: enrolled lead %s in campaign %s — %d slot(s)",
                        r["lead_id"], campaign_id, r["slots_created"],
                    )

    else:
        added_lead_ids = []

    # Trigger background email verification if requested
    if verify_emails and added_lead_ids:
        import asyncio
        asyncio.create_task(_run_background_verification(added_lead_ids))

    # When provider matching is disabled, still detect providers in the background
    # for leads that don't have one yet (future use / analytics).
    if not match_provider:
        needs_bg = [(lead_id, email) for _, lead_id, email, has_prov, _ in new_enrollments if not has_prov]
        if needs_bg:
            import asyncio
            asyncio.create_task(_detect_providers_background(needs_bg))

    return {
        "ok": True,
        "added": added,
        "already_enrolled": already_enrolled,
        "duplicate_leads": duplicate_leads,
        "duplicates_in_batch": duplicates_in_batch,
        "errors": errors,
        "results": results,
        "verification_queued": verify_emails and bool(added_lead_ids),
    }


# ── Background email verification ────────────────────────────────────────────

async def _detect_providers_background(lead_email_pairs: list[tuple[int, str]]) -> None:
    """Detect email provider for each lead via DNS MX lookup and persist the result."""
    from app.database import AsyncSessionLocal
    from app.email_provider import detect_provider_for_email

    async with AsyncSessionLocal() as db:
        for lead_id, email in lead_email_pairs:
            try:
                provider = await detect_provider_for_email(email)
                if provider:
                    lead_result = await db.execute(select(Lead).where(Lead.id == lead_id))
                    lead = lead_result.scalar_one_or_none()
                    if lead and lead.provider != provider:
                        lead.provider = provider
                        await db.flush()
                        log.info("Provider detected for lead %s: %s", lead_id, provider)
            except Exception as exc:
                log.debug("Provider detection failed for lead %s %s: %s", lead_id, email, exc)
        await db.commit()


async def _run_background_verification(lead_ids: list[int], *, reverify: bool = False):
    """Verify emails for the given lead IDs in the background.

    When *reverify* is True, leads that already have a verification status are
    re-checked, but only their status is updated when it actually changes.

    Valid leads are scheduled in rolling 60-second batches so that early
    finishers are not held up waiting for the full list to complete.
    """
    import asyncio as _asyncio
    from app.database import AsyncSessionLocal
    from app.app_settings import (
        get_setting,
        EMAIL_VERIFICATION_API_KEY,
        EMAIL_VERIFICATION_PROVIDER,
        EMAIL_VERIFICATION_ENABLED,
        EMAIL_VERIFICATION_CUSTOM_URL,
        EMAIL_VERIFICATION_CUSTOM_FIELD,
        EMAIL_VERIFICATION_CUSTOM_VALID_VALUES,
        EMAIL_VERIFICATION_CUSTOM_INVALID_VALUES,
        EMAIL_VERIFICATION_CUSTOM_METHOD,
    )
    from app.email_verification import verify_single, BLOCK_SEND_STATUSES, PENDING, CustomHttpProvider
    import json

    _FLUSH_INTERVAL = 60  # seconds between rolling schedule flushes

    async def _flush_valid(valid_ids: list[int], flush_db) -> None:
        """Schedule a batch of newly-verified valid leads (grouped by campaign)."""
        if not valid_ids:
            return
        from app.queue_ops import reserve_new_leads as _rsfnlb
        _cl_res = await flush_db.execute(
            select(CampaignLead).where(CampaignLead.lead_id.in_(valid_ids))
        )
        _campaign_groups: dict[int, list[int]] = {}
        for _cl in _cl_res.scalars().all():
            _campaign_groups.setdefault(_cl.campaign_id, []).append(_cl.id)
        for _cid, _cl_ids in _campaign_groups.items():
            try:
                await _rsfnlb(flush_db, _cl_ids, _cid)
                log.info("Batch-scheduled %d verified leads for campaign %s", len(_cl_ids), _cid)
            except Exception as _exc:
                log.exception("Failed to schedule verified leads for campaign %s: %s", _cid, _exc)
        await flush_db.commit()

    async with AsyncSessionLocal() as db:
        try:
            enabled = (await get_setting(db, EMAIL_VERIFICATION_ENABLED) or "false").lower() in ("true", "1", "yes")
            if not enabled:
                log.info("Email verification disabled, skipping background verification")
                return
            provider_name = await get_setting(db, EMAIL_VERIFICATION_PROVIDER) or "mailtester_ninja"

            # Build the verifier callable based on provider
            if provider_name == "custom":
                custom_url = await get_setting(db, EMAIL_VERIFICATION_CUSTOM_URL) or ""
                custom_field = await get_setting(db, EMAIL_VERIFICATION_CUSTOM_FIELD) or ""
                valid_vals = json.loads(await get_setting(db, EMAIL_VERIFICATION_CUSTOM_VALID_VALUES) or "[]")
                invalid_vals = json.loads(await get_setting(db, EMAIL_VERIFICATION_CUSTOM_INVALID_VALUES) or "[]")
                custom_method = await get_setting(db, EMAIL_VERIFICATION_CUSTOM_METHOD) or "GET"
                if not custom_url or "{email}" not in custom_url:
                    log.warning("Custom email verification provider has no valid URL template configured")
                    return
                _cp = CustomHttpProvider(custom_url, custom_field, valid_vals, invalid_vals, custom_method)
                async def _do_verify(email: str) -> "VerificationResult":  # type: ignore[name-defined]  # noqa: E731
                    return await _cp.verify(email, "")
            else:
                api_key = await get_setting(db, EMAIL_VERIFICATION_API_KEY) or ""
                if not api_key:
                    log.warning("Email verification enabled but no API key configured")
                    return
                async def _do_verify(email: str) -> "VerificationResult":  # type: ignore[name-defined]  # noqa: E731
                    return await verify_single(email, api_key, provider_name)

            # Mark leads as pending (skip if we are only re-verifying – they may
            # already have a status we want to compare against)
            result = await db.execute(select(Lead).where(Lead.id.in_(lead_ids)))
            leads = result.scalars().all()
            if not reverify:
                for lead in leads:
                    lead.email_verification_status = PENDING
                await db.commit()

            # Rolling buffer: accumulated valid lead IDs waiting to be scheduled.
            # We flush every _FLUSH_INTERVAL seconds so early-verified leads are
            # scheduled without waiting for the entire batch to finish.
            pending_valid: list[int] = []
            last_flush_at = _asyncio.get_event_loop().time()

            for lead in leads:
                try:
                    old_verif = lead.email_verification_status
                    old_status = lead.status

                    vr = await _do_verify(lead.email)

                    # Re-fetch to avoid stale state from other writers
                    result = await db.execute(select(Lead).where(Lead.id == lead.id))
                    fresh_lead = result.scalar_one_or_none()
                    if fresh_lead:
                        new_verif = vr.status
                        new_status = fresh_lead.status  # may change below

                        # In reverify mode skip update when nothing changed
                        verif_changed = old_verif != new_verif
                        if reverify and not verif_changed:
                            log.info(
                                "Reverify lead %s (%s): status unchanged (%s)",
                                lead.id, lead.email, old_verif,
                            )
                            continue

                        fresh_lead.email_verification_status = new_verif
                        fresh_lead.email_verification_result = vr.raw

                        if new_verif in BLOCK_SEND_STATUSES:
                            new_status = fresh_lead.status
                            # Remove any existing queue slots
                            cl_result = await db.execute(
                                select(CampaignLead.id).where(CampaignLead.lead_id == lead.id)
                            )
                            cl_ids = [r[0] for r in cl_result.all()]
                            if cl_ids:
                                await db.execute(
                                    delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids))
                                )
                        else:
                            pending_valid.append(lead.id)
                            new_status = fresh_lead.status

                        await db.commit()

                        # Per-lead change notification (useful for real-time UI polling)
                        if reverify and (verif_changed or old_status != new_status):
                            try:
                                from app.webhooks import fire_webhook_event as _fwe
                                async with AsyncSessionLocal() as _ndb:
                                    await _fwe(_ndb, "lead.verification_changed", {
                                        "lead_id": lead.id,
                                        "lead_email": lead.email,
                                        "old_verification_status": old_verif,
                                        "new_verification_status": new_verif,
                                        "old_lead_status": old_status,
                                        "new_lead_status": new_status,
                                    })
                            except Exception:
                                pass

                    log.info("Verified lead %s: %s - %s", lead.id, vr.status, vr.message)
                except Exception as exc:
                    log.exception("Failed to verify lead %s (%s): %s", lead.id, lead.email, exc)

                # Rolling flush: schedule accumulated valid leads every minute
                now = _asyncio.get_event_loop().time()
                if pending_valid and (now - last_flush_at) >= _FLUSH_INTERVAL:
                    await _flush_valid(pending_valid, db)
                    pending_valid = []
                    last_flush_at = _asyncio.get_event_loop().time()

            # Final flush for any remaining valid leads
            if pending_valid:
                await _flush_valid(pending_valid, db)

        except Exception as exc:
            log.exception("Background verification failed: %s", exc)
            # Record failure for health monitoring and fire alert event
            try:
                from app.app_settings import put_setting
                from app import time as _time
                err_msg = f"{type(exc).__name__}: {exc}"[:500]
                await put_setting(db, "email_verification_last_error", err_msg)
                await put_setting(db, "email_verification_last_error_at", _time.utcnow().isoformat() + "Z")
                from app.webhooks import fire_webhook_event
                await fire_webhook_event(db, "feature.error", {
                    "feature": "email_verification",
                    "label": "Email Verification",
                    "error": err_msg,
                })
                await db.commit()
            except Exception:
                pass


@router.post("/{campaign_id}/leads/verify")
async def trigger_verification_for_campaign(
    campaign_id: int,
    reverify: bool = Query(False, description="Re-verify already-verified leads"),
    db: AsyncSession = Depends(get_db),
):
    """Trigger email verification for leads in a campaign.

    By default only leads with no verification status are queued.  Pass
    ``?reverify=true`` to re-check leads that were already verified.
    The response always includes a ``needs_reverify`` boolean so the UI
    can prompt the user when there is nothing new to verify but verified
    leads exist.
    """
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    if not result.scalar_one_or_none():
        raise HTTPException(404, "Campaign not found")

    # Count already-verified leads for the needs_reverify hint
    verified_count_result = await db.execute(
        select(func.count())
        .select_from(Lead)
        .join(CampaignLead, CampaignLead.lead_id == Lead.id)
        .where(
            CampaignLead.campaign_id == campaign_id,
            Lead.email_verification_status.isnot(None),
        )
    )
    total_verified = verified_count_result.scalar() or 0

    if reverify:
        # Re-verify ALL leads (unverified + already-verified)
        result = await db.execute(
            select(Lead.id)
            .join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(CampaignLead.campaign_id == campaign_id)
        )
    else:
        # Normal mode: only leads with no status yet
        result = await db.execute(
            select(Lead.id)
            .join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(
                CampaignLead.campaign_id == campaign_id,
                Lead.email_verification_status.is_(None),
            )
        )
    lead_ids = [r[0] for r in result.all()]

    if not lead_ids:
        return {
            "ok": True,
            "message": "No unverified leads found",
            "queued": 0,
            "needs_reverify": total_verified > 0,
            "total_verified": total_verified,
        }

    import asyncio
    asyncio.create_task(_run_background_verification(lead_ids, reverify=reverify))
    return {"ok": True, "queued": len(lead_ids), "needs_reverify": False, "total_verified": total_verified}


@router.get("/{campaign_id}/leads/verification-status")
async def get_verification_status(
    campaign_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Return verification status summary for leads in a campaign."""
    from sqlalchemy import case
    result = await db.execute(
        select(
            Lead.email_verification_status,
            func.count().label("count"),
        )
        .join(CampaignLead, CampaignLead.lead_id == Lead.id)
        .where(CampaignLead.campaign_id == campaign_id)
        .group_by(Lead.email_verification_status)
    )
    rows = result.all()
    status_counts = {status or "unverified": count for status, count in rows}
    return {"statuses": status_counts}


# ---- Export leads as CSV ----
def _campaign_export_interest_where(interest: str | None):
    if interest is None or not str(interest).strip():
        return None
    s = interest.strip().lower()
    if s in ("none", "null", "unset", "clear", "empty"):
        return CampaignLead.interest_status.is_(None)
    if s in LEAD_INTERESTS:
        return CampaignLead.interest_status == s
    raise HTTPException(
        400,
        detail=f"Invalid interest filter {interest!r}; use unset or one of: {', '.join(sorted(LEAD_INTERESTS))}",
    )


@router.get("/{campaign_id}/leads/export")
async def export_campaign_leads(
    campaign_id: int,
    verification_status: str | None = Query(None, description="Filter by email verification status"),
    status: str | None = Query(None, description="Filter by per-campaign enrollment status"),
    interest: str | None = Query(
        None,
        description="Filter by interest on this enrollment (unset = null / cleared)",
    ),
    db: AsyncSession = Depends(get_db),
):
    """Stream this campaign's leads as CSV; memory stays at one batch."""
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    camp = result.scalar_one_or_none()
    if not camp:
        raise HTTPException(404, "Campaign not found")

    filters = [CampaignLead.campaign_id == campaign_id]
    if verification_status:
        if verification_status == "unverified":
            filters.append(Lead.email_verification_status.is_(None))
        else:
            filters.append(Lead.email_verification_status == verification_status)
    if status:
        filters.append(CampaignLead.enrollment_status == status.strip().lower())
    interest_where = _campaign_export_interest_where(interest)
    if interest_where is not None:
        filters.append(interest_where)

    batch_size = 500

    async def batch_leads(cursor: int | None):
        stmt = select(CampaignLead, Lead).join(Lead, CampaignLead.lead_id == Lead.id)
        stmt = stmt.where(*filters)
        if cursor is not None:
            stmt = stmt.where(CampaignLead.id < cursor)
        return (
            await db.execute(stmt.order_by(CampaignLead.id.desc()).limit(batch_size))
        ).all()

    # Header keys over the whole filtered selection, one batch at a time.
    all_keys: set[str] = set()
    cursor = None
    while True:
        stmt = select(CampaignLead.id, Lead.custom_data).join(Lead, CampaignLead.lead_id == Lead.id).where(*filters)
        if cursor is not None:
            stmt = stmt.where(CampaignLead.id < cursor)
        rows = (await db.execute(stmt.order_by(CampaignLead.id.desc()).limit(batch_size))).all()
        if not rows:
            break
        cursor = rows[-1][0]
        for _cl_id, cd in rows:
            if isinstance(cd, dict):
                all_keys.update(cd.keys())
    custom_keys = sorted(all_keys)
    header = list(_CAMPAIGN_LEADS_CSV_BUILTIN) + custom_keys

    async def rows():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)
        yield _csv_chunk(buf)

        cursor = None
        while True:
            batch = await batch_leads(cursor)
            if not batch:
                break
            cursor = batch[-1][0].id
            lead_ids = [lead.id for _cl, lead in batch]
            opened = {
                r[0]
                for r in (
                    await db.execute(
                        select(EmailLog.lead_id)
                        .where(
                            EmailLog.campaign_id == campaign_id,
                            EmailLog.lead_id.in_(lead_ids),
                            EmailLog.opened == True,  # noqa: E712
                        )
                        .distinct()
                    )
                ).all()
            }
            clicked = {
                r[0]
                for r in (
                    await db.execute(
                        select(EmailLog.lead_id)
                        .where(
                            EmailLog.campaign_id == campaign_id,
                            EmailLog.lead_id.in_(lead_ids),
                            EmailLog.clicked == True,  # noqa: E712
                        )
                        .distinct()
                    )
                ).all()
            }
            replied = {
                r[0]
                for r in (
                    await db.execute(
                        select(LeadReply.lead_id)
                        .join(
                            CampaignLead,
                            (LeadReply.lead_id == CampaignLead.lead_id)
                            & (LeadReply.campaign_id == CampaignLead.campaign_id),
                        )
                        .where(
                            LeadReply.campaign_id == campaign_id,
                            LeadReply.lead_id.in_(lead_ids),
                            or_(
                                LeadReply.classification.is_(None),
                                LeadReply.classification == "HUMAN_REPLY",
                            ),
                            or_(
                                CampaignLead.enrollment_status.is_(None),
                                CampaignLead.enrollment_status.notin_(["bounced", "unsubscribed"]),
                            ),
                            or_(
                                CampaignLead.interest_status.is_(None),
                                CampaignLead.interest_status.notin_(["out_of_office", "auto_reply"]),
                            ),
                        )
                        .distinct()
                    )
                ).all()
            }

            for cl, lead in batch:
                row = [
                    lead.email,
                    lead.name or "",
                    getattr(cl, "enrollment_status", None) or "active",
                    cl.interest_status or "",
                    lead.email_verification_status or "",
                    "1" if lead.id in opened else "0",
                    "1" if lead.id in clicked else "0",
                    "1" if lead.id in replied else "0",
                ]
                for k in custom_keys:
                    val = (lead.custom_data or {}).get(k, "")
                    row.append(str(val) if val is not None else "")
                writer.writerow(row)

            yield _csv_chunk(buf)

    safe_name = camp.name.replace(" ", "_").replace("/", "_")[:30]
    return StreamingResponse(
        rows(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="leads_{safe_name}.csv"'},
    )


# ---- Import leads from CSV ----
@router.post("/{campaign_id}/leads/import")
async def import_campaign_leads(
    campaign_id: int,
    file: UploadFile = File(...),
    skip_duplicates: bool = True,
    verify_emails: bool = False,
    confirm_only: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Import leads from a CSV file. Expects columns: email, name, and any custom fields."""
    campaign_result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    campaign_obj = campaign_result.scalar_one_or_none()
    if not campaign_obj:
        raise HTTPException(404, "Campaign not found")
    match_provider = getattr(campaign_obj, "match_lead_provider", False)

    if campaign_obj.owner_id is not None:
        from app.billing import enforce_contact_quota

        owner_u = await db.get(User, campaign_obj.owner_id)
        if owner_u is not None:
            await enforce_contact_quota(db, owner_u, adding_count=0)

    uploaded_size = getattr(file, "size", None)
    if uploaded_size and uploaded_size > IMPORT_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"CSV is larger than {IMPORT_MAX_BYTES // (1024 * 1024)} MB; split the file",
        )

    # A TextIOWrapper over the spooled upload keeps memory flat: rows are read
    # once and processed in fixed batches.
    spooled = getattr(file, "file", None)
    if spooled is not None:
        text_stream = io.TextIOWrapper(spooled, encoding="utf-8-sig", newline="")
    else:
        text_stream = io.StringIO((await file.read()).decode("utf-8-sig"))
    try:
        reader = CsvLeadReader(text_stream)
    except CsvImportError as e:
        raise HTTPException(400, str(e)) from e

    if confirm_only:
        try:
            return await preview_csv_import(reader)
        except CsvImportError as e:
            raise HTTPException(400, str(e)) from e

    try:
        result = await process_csv_import(
            db,
            campaign=campaign_obj,
            reader=reader,
            skip_duplicates=skip_duplicates,
            verify_emails=verify_emails,
        )
    except CsvImportError as e:
        raise HTTPException(400, str(e)) from e

    if verify_emails and result["verification_lead_ids"]:
        asyncio.create_task(_run_background_verification(result["verification_lead_ids"]))

    # When provider matching is disabled, still detect providers in the
    # background for leads that don't have one yet.
    if not match_provider and result["needs_bg"]:
        asyncio.create_task(_detect_providers_background(result["needs_bg"]))

    return {
        "ok": True,
        "added": result["added"],
        "already_enrolled": result["already_enrolled"],
        "duplicate_leads": result["duplicate_leads"],
        "duplicates_in_batch": result["duplicates_in_batch"],
        "errors": result["errors"],
        "total_rows": result["total_rows"],
        "verification_queued": verify_emails and bool(result["verification_lead_ids"]),
    }


@router.post("/{campaign_id}/leads/import/async")
async def import_campaign_leads_async(
    campaign_id: int,
    file: UploadFile = File(...),
    skip_duplicates: bool = True,
    verify_emails: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """Queue a CSV import as a durable job and return its progress id.

    The upload is staged on disk and each batch commits with its row offset, so
    a restart resumes the import instead of losing it or duplicating enrollments.
    """
    campaign = await db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(404, "Campaign not found")

    if campaign.owner_id is not None:
        from app.billing import enforce_contact_quota

        owner_u = await db.get(User, campaign.owner_id)
        if owner_u is not None:
            await enforce_contact_quota(db, owner_u, adding_count=0)

    uploaded_size = getattr(file, "size", None)
    if uploaded_size and uploaded_size > IMPORT_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"CSV is larger than {IMPORT_MAX_BYTES // (1024 * 1024)} MB; split the file",
        )

    purge_stale_staged_imports()
    spooled = getattr(file, "file", None)
    data = (
        await asyncio.to_thread(spooled.read)
        if spooled is not None
        else await file.read()
    )
    if len(data) > IMPORT_MAX_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"CSV is larger than {IMPORT_MAX_BYTES // (1024 * 1024)} MB; split the file",
        )

    path = stage_csv_bytes(data)
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            CsvLeadReader(fh)
    except CsvImportError as e:
        delete_staged_import(path)
        raise HTTPException(400, str(e)) from e

    job = await enqueue_job(
        db,
        "csv_import",
        {
            "campaign_id": campaign_id,
            "staged_path": str(path),
            "skip_duplicates": skip_duplicates,
            "verify_emails": verify_emails,
            "row_offset": 0,
            "added": 0,
            "already_enrolled": 0,
            "duplicates_in_batch": 0,
            "errors": 0,
            "duplicate_leads": [],
        },
        max_attempts=5,
    )
    await db.flush()
    job.payload = {**job.payload, "job_id": job.id}
    await db.commit()
    return {"job_id": job.id, "status": job.status, "row_offset": 0}


@router.get("/{campaign_id}/leads/import/{job_id}")
async def import_campaign_leads_status(
    campaign_id: int,
    job_id: int,
    db: AsyncSession = Depends(get_db),
):
    job = await db.get(BackgroundJob, job_id)
    payload = (job.payload or {}) if job is not None else {}
    if (
        job is None
        or job.kind != "csv_import"
        or int(payload.get("campaign_id") or -1) != campaign_id
    ):
        raise HTTPException(404, "Import job not found")
    counted = sum(
        int(payload.get(key) or 0)
        for key in ("added", "already_enrolled", "duplicates_in_batch", "errors")
    )
    return {
        "job_id": job.id,
        "status": job.status,
        "row_offset": int(payload.get("row_offset") or 0),
        "added": int(payload.get("added") or 0),
        "already_enrolled": int(payload.get("already_enrolled") or 0),
        "duplicates_in_batch": int(payload.get("duplicates_in_batch") or 0),
        "errors": int(payload.get("errors") or 0),
        "total_rows": counted,
        "duplicate_leads": payload.get("duplicate_leads") or [],
        "error": job.last_error or "",
    }


@router.post("/{campaign_id}/leads/detect-providers")
async def detect_campaign_lead_providers(
    campaign_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Trigger background MX-based provider detection for all leads in this campaign.

    Updates ``lead.provider`` for every enrolled lead that does not yet have
    a detected provider (or re-detects if force=true).  Detection runs
    asynchronously; the endpoint returns immediately.
    """
    result = await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    if not result.scalar_one_or_none():
        raise HTTPException(404, "Campaign not found")

    # Fetch all distinct leads enrolled in this campaign
    lead_result = await db.execute(
        select(Lead.id, Lead.email)
        .join(CampaignLead, CampaignLead.lead_id == Lead.id)
        .where(CampaignLead.campaign_id == campaign_id)
        .distinct()
    )
    pairs = [(row.id, row.email) for row in lead_result.all()]

    if pairs:
        import asyncio
        asyncio.create_task(_detect_providers_background(pairs))

    return {"ok": True, "queued": len(pairs)}


# ---------------------------------------------------------------------------
# Explicit Campaign Approval, Start, Pause, Resume & Cancel Controls
# ---------------------------------------------------------------------------


async def _validate_campaign_ready_for_approval(
    db: AsyncSession, campaign: Campaign, user: User
) -> dict:
    from app.billing import enforce_send_quota_or_raise

    blockers: list[str] = []
    warnings: list[str] = []

    inbox_rows = (
        await db.execute(
            select(Inbox)
            .join(CampaignInbox, CampaignInbox.inbox_id == Inbox.id)
            .where(
                CampaignInbox.campaign_id == campaign.id,
                Inbox.is_deleted.isnot(True),
                Inbox.paused.isnot(True),
            )
        )
    ).scalars().all()
    if not inbox_rows:
        blockers.append("Assign at least one active, non-paused sending inbox.")

    seq_count = int(
        (
            await db.scalar(
                select(func.count(Sequence.id)).where(Sequence.campaign_id == campaign.id)
            )
        )
        or 0
    )
    if seq_count <= 0:
        blockers.append("Add at least one email sequence step before starting.")

    days = campaign.sending_days or []
    if not days:
        blockers.append("Select at least one sending day.")
    start_h = campaign.sending_hours_start or "09:00"
    end_h = campaign.sending_hours_end or "17:00"
    if end_h <= start_h:
        blockers.append("Sending window end time must be after start time.")

    total_leads = int(
        (
            await db.scalar(
                select(func.count(CampaignLead.id)).where(CampaignLead.campaign_id == campaign.id)
            )
        )
        or 0
    )
    if total_leads == 0:
        warnings.append("No leads are enrolled yet. You can still start or add leads afterward.")

    unknown_tz_leads = int(
        (
            await db.scalar(
                select(func.count(CampaignLead.id))
                .join(Lead, Lead.id == CampaignLead.lead_id)
                .where(
                    CampaignLead.campaign_id == campaign.id,
                    or_(Lead.timezone.is_(None), Lead.timezone == ""),
                )
            )
        )
        or 0
    )
    if getattr(campaign, "schedule_mode", "sender_timezone") == "prospect_local_timezone" and unknown_tz_leads > 0:
        fb = getattr(campaign, "fallback_timezone", None) or "UTC"
        warnings.append(
            f"{unknown_tz_leads} enrolled lead(s) have an unknown timezone and will use fallback timezone '{fb}'."
        )

    await enforce_send_quota_or_raise(db, user)

    return {
        "campaign_id": campaign.id,
        "name": campaign.name,
        "approval_status": getattr(campaign, "approval_status", "DRAFT") or "DRAFT",
        "status": campaign.status,
        "paused": bool(campaign.paused),
        "config_version": int(getattr(campaign, "config_version", 1) or 1),
        "approved_version": getattr(campaign, "approved_version", None),
        "active_inboxes": len(inbox_rows),
        "inbox_emails": [ib.email for ib in inbox_rows],
        "sequence_steps": seq_count,
        "total_leads": total_leads,
        "unknown_timezone_leads": unknown_tz_leads,
        "schedule_mode": getattr(campaign, "schedule_mode", "sender_timezone") or "sender_timezone",
        "timezone": campaign.timezone,
        "fallback_timezone": getattr(campaign, "fallback_timezone", None) or "UTC",
        "sending_days": days,
        "sending_hours_start": start_h,
        "sending_hours_end": end_h,
        "ready": len(blockers) == 0,
        "blockers": blockers,
        "warnings": warnings,
    }


@router.get("/{campaign_id}/approval-summary")
async def get_campaign_approval_summary(
    campaign_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")
    return await _validate_campaign_ready_for_approval(db, campaign, user)


@router.post("/{campaign_id}/start", response_model=CampaignResponse)
async def start_campaign(
    campaign_id: int,
    body: CampaignApprovalAction,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Explicitly approve and activate a campaign for sending."""
    if not body.confirm:
        raise HTTPException(
            400,
            "Explicit user confirmation (confirm=true) is required to start sending.",
        )

    stmt = select(Campaign).where(Campaign.id == campaign_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    campaign = (await db.execute(stmt)).scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    cur_ver = int(getattr(campaign, "config_version", 1) or 1)
    if body.expected_config_version is not None and int(body.expected_config_version) != cur_ver:
        raise HTTPException(
            409,
            f"Campaign configuration changed (expected version {body.expected_config_version}, current {cur_ver}). Review summary again before starting.",
        )

    # Idempotent handling for accidental double-clicks at same config version
    if (
        str(getattr(campaign, "approval_status", "DRAFT") or "").upper() == "APPROVED"
        and not bool(campaign.paused)
        and getattr(campaign, "approved_version", None) == cur_ver
    ):
        inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
        return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))

    summary = await _validate_campaign_ready_for_approval(db, campaign, user)
    if not summary["ready"]:
        raise HTTPException(400, "; ".join(summary["blockers"]))

    campaign.approval_status = "APPROVED"
    campaign.approved_by_user_id = user.id
    campaign.approved_at = time_provider.utcnow()
    campaign.approved_version = cur_ver
    campaign.paused = False
    campaign.status = "active"
    await db.commit()

    from app.routers.schedule import enqueue_campaign_recalculate

    await enqueue_campaign_recalculate(campaign_id, background_tasks)
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))


@router.post("/{campaign_id}/pause", response_model=CampaignResponse)
async def pause_campaign(
    campaign_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    campaign.paused = True
    campaign.status = "paused"
    if str(getattr(campaign, "approval_status", "DRAFT") or "").upper() == "APPROVED":
        campaign.approval_status = "PAUSED"
    await db.commit()

    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))


@router.post("/{campaign_id}/resume", response_model=CampaignResponse)
async def resume_campaign(
    campaign_id: int,
    background_tasks: BackgroundTasks,
    body: Optional[CampaignApprovalAction] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Resume a paused campaign while preserving approval version integrity."""
    stmt = select(Campaign).where(Campaign.id == campaign_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    campaign = (await db.execute(stmt)).scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    cur_ver = int(getattr(campaign, "config_version", 1) or 1)
    cur_approval = str(getattr(campaign, "approval_status", "DRAFT") or "DRAFT").upper()
    if cur_approval in ("DRAFT", "PENDING_APPROVAL", "CANCELLED") or getattr(campaign, "approved_version", None) != cur_ver:
        if body is None or not body.confirm:
            raise HTTPException(
                400,
                "Campaign requires explicit Start confirmation before resuming after edits or cancellation.",
            )
        campaign.approved_by_user_id = user.id
        campaign.approved_at = time_provider.utcnow()
        campaign.approved_version = cur_ver

    summary = await _validate_campaign_ready_for_approval(db, campaign, user)
    if not summary["ready"]:
        raise HTTPException(400, "; ".join(summary["blockers"]))

    campaign.approval_status = "APPROVED"
    campaign.paused = False
    campaign.status = "active"
    await db.commit()

    from app.routers.schedule import enqueue_campaign_recalculate

    await enqueue_campaign_recalculate(campaign_id, background_tasks)
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))


@router.post("/{campaign_id}/cancel", response_model=CampaignResponse)
async def cancel_campaign(
    campaign_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Cancel a campaign, revoking approval and clearing unsent queue slots without deleting sent history."""
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == campaign_id))
    ).scalar_one_or_none()
    if not campaign:
        raise HTTPException(404, "Campaign not found")

    campaign.paused = True
    campaign.status = "cancelled"
    campaign.approval_status = "CANCELLED"
    campaign.approved_version = None
    cl_ids = (
        await db.execute(select(CampaignLead.id).where(CampaignLead.campaign_id == campaign_id))
    ).scalars().all()
    if cl_ids:
        await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids)))
    await db.commit()

    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)
    inbox_map = await _get_inbox_ids_for_campaigns(db, [campaign_id])
    return _campaign_to_response(campaign, inbox_map.get(campaign_id, []))
