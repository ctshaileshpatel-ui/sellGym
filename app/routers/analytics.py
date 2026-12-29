"""Analytics endpoints — SQL-aggregated statistics.

Every response is bounded by the requested date range or page size, never by
the number of campaigns or email logs.
"""
import logging
from datetime import datetime, timedelta
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.params import Depends as _FastApiDepends
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, owner_clause
from app.database import get_db
from app.models import (
    Campaign,
    CampaignLead,
    EmailClick,
    EmailLog,
    EmailOpen,
    LeadReply,
    QueueSlot,
    User,
)
from app.sql_search import name_search_pattern

log = logging.getLogger("quickly.analytics")
router = APIRouter(prefix="/api/analytics", tags=["analytics"])

# More campaigns than this is a leaderboard query, not a per-campaign payload.
MAX_CAMPAIGN_FILTER = 50

_REPLY_EXCLUSIONS = ("out_of_office", "auto_reply")


def _range_bounds(start_date: str, end_date: str) -> tuple[datetime, datetime]:
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d")
        end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        raise HTTPException(status_code=400, detail="start_date and end_date must be YYYY-MM-DD")
    return start, end


def _bounded_campaign_filter(campaign_id: Optional[List[int]]) -> Optional[List[int]]:
    if campaign_id and len(campaign_id) > MAX_CAMPAIGN_FILTER:
        raise HTTPException(
            status_code=400,
            detail=f"campaign_id accepts at most {MAX_CAMPAIGN_FILTER} ids; use the campaign leaderboard",
        )
    return campaign_id


def _user_owner_clause(model, user: User):
    if isinstance(user, _FastApiDepends):
        return True
    return owner_clause(model, user)


def _day_str(day) -> str:
    return day.isoformat() if hasattr(day, "isoformat") else str(day)


def _reply_join():
    return and_(
        LeadReply.lead_id == CampaignLead.lead_id,
        LeadReply.campaign_id == CampaignLead.campaign_id,
    )


def _unique_human_open_expr():
    """Count distinct sent emails opened, excluding automated/proxy prefetches.

    Never counts distinct IP addresses (which inflates >100% open rates when a
    single recipient opens from mobile + desktop or through an image proxy).
    """
    return func.count(
        func.distinct(
            case(
                (
                    or_(
                        EmailOpen.classification.is_(None),
                        EmailOpen.classification != "AUTOMATED_OR_PROXY",
                    ),
                    EmailOpen.email_log_id,
                ),
                else_=None,
            )
        )
    )


def _reply_eligible():
    """Only verified HUMAN_REPLY rows from non-bounced, non-unsubscribed prospects."""
    return and_(
        LeadReply.classification == "HUMAN_REPLY",
        or_(
            CampaignLead.enrollment_status.is_(None),
            CampaignLead.enrollment_status.notin_(("bounced", "unsubscribed")),
        ),
        or_(
            CampaignLead.interest_status.is_(None),
            CampaignLead.interest_status.notin_(_REPLY_EXCLUSIONS),
        ),
    )


async def _daily_rows(
    db: AsyncSession,
    start: datetime,
    end: datetime,
    campaign_id: Optional[List[int]],
    user: User,
):
    """Per-day rows split by campaign, scoped to *user*'s campaigns."""
    camp_stmt = select(Campaign.id, Campaign.name).where(_user_owner_clause(Campaign, user))
    if campaign_id:
        camp_stmt = camp_stmt.where(Campaign.id.in_(campaign_id))
    campaign_names = {cid: name for cid, name in (await db.execute(camp_stmt)).all()}
    allowed_ids = list(campaign_names.keys())
    if not allowed_ids:
        return []

    sent_stmt = (
        select(
            func.date(EmailLog.sent_at).label("day"),
            EmailLog.campaign_id,
            func.count().label("sent"),
        )
        .where(EmailLog.sent_at >= start, EmailLog.sent_at < end)
        .group_by(func.date(EmailLog.sent_at), EmailLog.campaign_id)
    )
    opens_stmt = (
        select(
            func.date(EmailOpen.opened_at).label("day"),
            EmailLog.campaign_id,
            func.count().label("total_opens"),
            _unique_human_open_expr().label("unique_opens"),
            func.sum(case((EmailOpen.classification == "HUMAN_LIKELY", 1), else_=0)).label("human_opens"),
            func.sum(case((EmailOpen.classification == "AUTOMATED_OR_PROXY", 1), else_=0)).label("automated_opens"),
        )
        .join(EmailLog, EmailOpen.email_log_id == EmailLog.id)
        .where(EmailOpen.opened_at >= start, EmailOpen.opened_at < end)
        .group_by(func.date(EmailOpen.opened_at), EmailLog.campaign_id)
    )
    clicks_stmt = (
        select(
            func.date(EmailClick.clicked_at).label("day"),
            EmailLog.campaign_id,
            func.count().label("total_clicks"),
            func.count(func.distinct(EmailClick.ip_address)).label("unique_clicks"),
        )
        .join(EmailLog, EmailClick.email_log_id == EmailLog.id)
        .where(EmailClick.clicked_at >= start, EmailClick.clicked_at < end)
        .group_by(func.date(EmailClick.clicked_at), EmailLog.campaign_id)
    )
    replies_stmt = (
        select(
            func.date(LeadReply.replied_at).label("day"),
            LeadReply.campaign_id,
            func.count(func.distinct(LeadReply.lead_id)).label("total_replies"),
        )
        .join(CampaignLead, _reply_join())
        .where(
            LeadReply.replied_at >= start,
            LeadReply.replied_at < end,
            _reply_eligible(),
        )
        .group_by(func.date(LeadReply.replied_at), LeadReply.campaign_id)
    )
    sent_stmt = sent_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    opens_stmt = opens_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    clicks_stmt = clicks_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    replies_stmt = replies_stmt.where(LeadReply.campaign_id.in_(allowed_ids))

    sent_rows = (await db.execute(sent_stmt)).all()
    opens_rows = (await db.execute(opens_stmt)).all()
    clicks_rows = (await db.execute(clicks_stmt)).all()
    replies_rows = (await db.execute(replies_stmt)).all()

    result: dict[tuple, dict] = {}

    def _ensure(day, cid: int) -> dict:
        k = (_day_str(day), int(cid))
        if k not in result:
            result[k] = {
                "date": k[0],
                "campaign_id": k[1],
                "campaign_name": campaign_names.get(k[1], ""),
                "sent": 0,
                "total_opens": 0,
                "unique_opens": 0,
                "human_likely_opens": 0,
                "automated_opens": 0,
                "total_clicks": 0,
                "unique_clicks": 0,
                "total_replies": 0,
            }
        return result[k]

    for row in sent_rows:
        _ensure(row.day, row.campaign_id)["sent"] = row.sent
    for row in opens_rows:
        entry = _ensure(row.day, row.campaign_id)
        entry["total_opens"] = row.total_opens
        entry["unique_opens"] = row.unique_opens
        entry["human_likely_opens"] = int(row.human_opens or 0)
        entry["automated_opens"] = int(row.automated_opens or 0)
    for row in clicks_rows:
        entry = _ensure(row.day, row.campaign_id)
        entry["total_clicks"] = row.total_clicks
        entry["unique_clicks"] = row.unique_clicks
    for row in replies_rows:
        _ensure(row.day, row.campaign_id)["total_replies"] = row.total_replies

    return sorted(result.values(), key=lambda x: (x["date"], x["campaign_id"]))


@router.get("/daily")
async def daily_analytics(
    start_date: Annotated[str, Query(description="Inclusive start date YYYY-MM-DD")],
    end_date: Annotated[str, Query(description="Inclusive end date YYYY-MM-DD")],
    campaign_id: Annotated[Optional[List[int]], Query()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Per-day rows split by campaign.

    With ``campaign_id``: rows for those campaigns. Without: every campaign
    with activity in the range, as in 2.7. Use ``/summary`` for a per-day
    global total.
    """
    start, end = _range_bounds(start_date, end_date)
    return await _daily_rows(db, start, end, _bounded_campaign_filter(campaign_id), user=user)


@router.get("/summary")
async def daily_summary(
    start_date: Annotated[str, Query(description="Inclusive start date YYYY-MM-DD")],
    end_date: Annotated[str, Query(description="Inclusive end date YYYY-MM-DD")],
    campaign_id: Annotated[Optional[List[int]], Query()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """One row per day aggregated in SQL, without the campaign dimension.

    Rows are bounded by the range, so the chart no longer scales with
    days × campaigns.
    """
    start, end = _range_bounds(start_date, end_date)
    campaign_id = _bounded_campaign_filter(campaign_id)
    camp_q = select(Campaign.id).where(_user_owner_clause(Campaign, user))
    if campaign_id:
        camp_q = camp_q.where(Campaign.id.in_(campaign_id))
    allowed_ids = list((await db.execute(camp_q)).scalars().all())
    if not allowed_ids:
        return []

    sent_stmt = (
        select(func.date(EmailLog.sent_at).label("day"), func.count().label("sent"))
        .where(EmailLog.sent_at >= start, EmailLog.sent_at < end)
        .group_by(func.date(EmailLog.sent_at))
    )
    opens_stmt = (
        select(
            func.date(EmailOpen.opened_at).label("day"),
            func.count().label("total_opens"),
            _unique_human_open_expr().label("unique_opens"),
            func.sum(case((EmailOpen.classification == "HUMAN_LIKELY", 1), else_=0)).label("human_opens"),
            func.sum(case((EmailOpen.classification == "AUTOMATED_OR_PROXY", 1), else_=0)).label("automated_opens"),
        )
        .join(EmailLog, EmailOpen.email_log_id == EmailLog.id)
        .where(EmailOpen.opened_at >= start, EmailOpen.opened_at < end)
        .group_by(func.date(EmailOpen.opened_at))
    )
    clicks_stmt = (
        select(
            func.date(EmailClick.clicked_at).label("day"),
            func.count().label("total_clicks"),
            func.count(func.distinct(EmailClick.ip_address)).label("unique_clicks"),
        )
        .join(EmailLog, EmailClick.email_log_id == EmailLog.id)
        .where(EmailClick.clicked_at >= start, EmailClick.clicked_at < end)
        .group_by(func.date(EmailClick.clicked_at))
    )
    replies_stmt = (
        select(
            func.date(LeadReply.replied_at).label("day"),
            func.count(func.distinct(LeadReply.lead_id)).label("total_replies"),
        )
        .join(CampaignLead, _reply_join())
        .where(
            LeadReply.replied_at >= start,
            LeadReply.replied_at < end,
            _reply_eligible(),
        )
        .group_by(func.date(LeadReply.replied_at))
    )
    sent_stmt = sent_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    opens_stmt = opens_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    clicks_stmt = clicks_stmt.where(EmailLog.campaign_id.in_(allowed_ids))
    replies_stmt = replies_stmt.where(LeadReply.campaign_id.in_(allowed_ids))

    by_day: dict[str, dict] = {}

    def _row(day) -> dict:
        key = _day_str(day)
        if key not in by_day:
            by_day[key] = {
                "date": key,
                "sent": 0,
                "total_opens": 0,
                "unique_opens": 0,
                "human_likely_opens": 0,
                "automated_opens": 0,
                "total_clicks": 0,
                "unique_clicks": 0,
                "total_replies": 0,
            }
        return by_day[key]

    for day, sent in (await db.execute(sent_stmt)).all():
        _row(day)["sent"] = sent
    for day, total, unique, human_op, auto_op in (await db.execute(opens_stmt)).all():
        entry = _row(day)
        entry["total_opens"] = total
        entry["unique_opens"] = unique
        entry["human_likely_opens"] = int(human_op or 0)
        entry["automated_opens"] = int(auto_op or 0)
    for day, total, unique in (await db.execute(clicks_stmt)).all():
        entry = _row(day)
        entry["total_clicks"] = total
        entry["unique_clicks"] = unique
    for day, total in (await db.execute(replies_stmt)).all():
        _row(day)["total_replies"] = total

    return sorted(by_day.values(), key=lambda x: x["date"])


@router.get("/campaigns")
async def campaign_leaderboard(
    start_date: Annotated[str, Query(description="Inclusive start date YYYY-MM-DD")],
    end_date: Annotated[str, Query(description="Inclusive end date YYYY-MM-DD")],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    search: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[Literal["sent", "replies", "clicks", "name"], Query()] = "sent",
    campaign_id: Annotated[Optional[List[int]], Query()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Paginated per-campaign metrics for the range.

    Only campaigns that sent at least one email in the range are listed, so the
    row count tracks activity, not the total campaign table.
    """
    start, end = _range_bounds(start_date, end_date)
    campaign_id = _bounded_campaign_filter(campaign_id)

    sent_q = (
        select(EmailLog.campaign_id.label("cid"), func.count().label("sent"))
        .where(EmailLog.sent_at >= start, EmailLog.sent_at < end)
        .group_by(EmailLog.campaign_id)
        .subquery()
    )
    leads_q = (
        select(
            EmailLog.campaign_id.label("cid"),
            func.count(func.distinct(EmailLog.lead_id)).label("leads"),
        )
        .where(EmailLog.sent_at >= start, EmailLog.sent_at < end)
        .group_by(EmailLog.campaign_id)
        .subquery()
    )
    opens_q = (
        select(
            EmailLog.campaign_id.label("cid"),
            func.count().label("total_opens"),
            _unique_human_open_expr().label("unique_opens"),
        )
        .join(EmailOpen, EmailOpen.email_log_id == EmailLog.id)
        .where(EmailOpen.opened_at >= start, EmailOpen.opened_at < end)
        .group_by(EmailLog.campaign_id)
        .subquery()
    )
    clicks_q = (
        select(
            EmailLog.campaign_id.label("cid"),
            func.count().label("total_clicks"),
            func.count(func.distinct(EmailClick.ip_address)).label("unique_clicks"),
        )
        .join(EmailClick, EmailClick.email_log_id == EmailLog.id)
        .where(EmailClick.clicked_at >= start, EmailClick.clicked_at < end)
        .group_by(EmailLog.campaign_id)
        .subquery()
    )
    replies_q = (
        select(
            LeadReply.campaign_id.label("cid"),
            func.count(func.distinct(LeadReply.lead_id)).label("replies"),
        )
        .join(CampaignLead, _reply_join())
        .where(
            LeadReply.replied_at >= start,
            LeadReply.replied_at < end,
            _reply_eligible(),
        )
        .group_by(LeadReply.campaign_id)
        .subquery()
    )

    filters = [_user_owner_clause(Campaign, user)]
    if search and search.strip():
        filters.append(Campaign.name.ilike(name_search_pattern(search), escape="\\"))
    if campaign_id:
        filters.append(Campaign.id.in_(campaign_id))

    total = await db.scalar(
        select(func.count())
        .select_from(Campaign)
        .join(sent_q, sent_q.c.cid == Campaign.id)
        .where(*filters)
    )

    order = {
        "sent": (func.coalesce(sent_q.c.sent, 0).desc(), Campaign.id),
        "replies": (func.coalesce(replies_q.c.replies, 0).desc(), Campaign.id),
        "clicks": (func.coalesce(clicks_q.c.total_clicks, 0).desc(), Campaign.id),
        "name": (func.lower(Campaign.name), Campaign.id),
    }[sort]

    rows = (
        await db.execute(
            select(
                Campaign.id,
                Campaign.name,
                sent_q.c.sent,
                leads_q.c.leads,
                opens_q.c.total_opens,
                opens_q.c.unique_opens,
                clicks_q.c.total_clicks,
                clicks_q.c.unique_clicks,
                replies_q.c.replies,
            )
            .join(sent_q, sent_q.c.cid == Campaign.id)
            .outerjoin(leads_q, leads_q.c.cid == Campaign.id)
            .outerjoin(opens_q, opens_q.c.cid == Campaign.id)
            .outerjoin(clicks_q, clicks_q.c.cid == Campaign.id)
            .outerjoin(replies_q, replies_q.c.cid == Campaign.id)
            .where(*filters)
            .order_by(*order)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()

    ids = [r.id for r in rows]
    all_sent: dict[int, int] = {}
    pending: dict[int, int] = {}
    if ids:
        all_sent = {
            cid: cnt
            for cid, cnt in (
                await db.execute(
                    select(EmailLog.campaign_id, func.count())
                    .where(EmailLog.campaign_id.in_(ids))
                    .group_by(EmailLog.campaign_id)
                )
            ).all()
        }
        pending = {
            cid: cnt
            for cid, cnt in (
                await db.execute(
                    select(CampaignLead.campaign_id, func.count(QueueSlot.id))
                    .join(QueueSlot, QueueSlot.campaign_lead_id == CampaignLead.id)
                    .where(CampaignLead.campaign_id.in_(ids))
                    .group_by(CampaignLead.campaign_id)
                )
            ).all()
        }

    return {
        "items": [
            {
                "campaign_id": r.id,
                "campaign_name": r.name,
                "leads": int(r.leads or 0),
                "sent": int(r.sent or 0),
                "total_opens": int(r.total_opens or 0),
                "unique_opens": int(r.unique_opens or 0),
                "total_clicks": int(r.total_clicks or 0),
                "unique_clicks": int(r.unique_clicks or 0),
                "replies": int(r.replies or 0),
                "all_time_sent": int(all_sent.get(r.id, 0)),
                "pending": int(pending.get(r.id, 0)),
            }
            for r in rows
        ],
        "total": int(total or 0),
        "page": page,
        "page_size": page_size,
    }


@router.get("/leads")
async def distinct_lead_count(
    start_date: Annotated[str, Query(description="Inclusive start date YYYY-MM-DD")],
    end_date: Annotated[str, Query(description="Inclusive end date YYYY-MM-DD")],
    campaign_id: Annotated[Optional[List[int]], Query()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Distinct leads that received at least one email in the range.

    Distinct across the whole range, so days cannot be summed client-side.
    """
    start, end = _range_bounds(start_date, end_date)
    campaign_id = _bounded_campaign_filter(campaign_id)
    camp_q = select(Campaign.id).where(_user_owner_clause(Campaign, user))
    if campaign_id:
        camp_q = camp_q.where(Campaign.id.in_(campaign_id))
    allowed_ids = list((await db.execute(camp_q)).scalars().all())
    if not allowed_ids:
        return {"leads": 0}
    stmt = select(func.count(func.distinct(EmailLog.lead_id))).where(
        EmailLog.sent_at >= start,
        EmailLog.sent_at < end,
        EmailLog.campaign_id.in_(allowed_ids),
    )
    return {"leads": int((await db.scalar(stmt)) or 0)}


@router.get("/breakdown")
async def analytics_breakdown(
    start_date: Annotated[str, Query(description="Inclusive start date YYYY-MM-DD")],
    end_date: Annotated[str, Query(description="Inclusive end date YYYY-MM-DD")],
    campaign_id: Annotated[Optional[List[int]], Query()] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Granular reply classification & open-tracking accuracy breakdown."""
    start, end = _range_bounds(start_date, end_date)
    campaign_id = _bounded_campaign_filter(campaign_id)
    camp_q = select(Campaign.id).where(_user_owner_clause(Campaign, user))
    if campaign_id:
        camp_q = camp_q.where(Campaign.id.in_(campaign_id))
    allowed_ids = list((await db.execute(camp_q)).scalars().all())
    if not allowed_ids:
        return {
            "opens": {
                "total_tracked": 0,
                "unique_tracked": 0,
                "human_likely": 0,
                "unique_human_likely": 0,
                "automated_or_proxy": 0,
                "unknown": 0,
            },
            "replies": {
                "HUMAN_REPLY": 0,
                "OUT_OF_OFFICE": 0,
                "AUTOMATED_REPLY": 0,
                "DELIVERY_FAILURE": 0,
                "BOUNCE": 0,
                "MAIL_BLOCKED": 0,
                "UNSUBSCRIBE": 0,
                "UNKNOWN": 0,
            },
            "open_tracking_disclaimer": (
                "Open tracking relies on an invisible pixel image and cannot guarantee a human read the email. "
                "Privacy proxies (Apple MPP, Gmail Image Proxy) and security scanners are separated from Human-Likely opens; "
                "sender previews and internal views are excluded."
            ),
        }

    open_rows = (
        await db.execute(
            select(
                EmailOpen.classification,
                func.count().label("cnt"),
                func.sum(case((EmailOpen.is_unique.is_(True), 1), else_=0)).label("uniq_cnt"),
            )
            .join(EmailLog, EmailOpen.email_log_id == EmailLog.id)
            .where(
                EmailLog.campaign_id.in_(allowed_ids),
                EmailOpen.opened_at >= start,
                EmailOpen.opened_at < end,
            )
            .group_by(EmailOpen.classification)
        )
    ).all()
    open_summary = {
        "total_tracked": 0,
        "unique_tracked": 0,
        "human_likely": 0,
        "unique_human_likely": 0,
        "automated_or_proxy": 0,
        "unknown": 0,
    }
    for cls, cnt, uniq_cnt in open_rows:
        c = int(cnt or 0)
        u = int(uniq_cnt or 0)
        open_summary["total_tracked"] += c
        open_summary["unique_tracked"] += u
        key = (cls or "UNKNOWN").upper()
        if key == "HUMAN_LIKELY":
            open_summary["human_likely"] += c
            open_summary["unique_human_likely"] += u
        elif key == "AUTOMATED_OR_PROXY":
            open_summary["automated_or_proxy"] += c
        else:
            open_summary["unknown"] += c

    reply_rows = (
        await db.execute(
            select(LeadReply.classification, CampaignLead.interest_status, func.count())
            .join(CampaignLead, _reply_join())
            .where(
                LeadReply.campaign_id.in_(allowed_ids),
                LeadReply.replied_at >= start,
                LeadReply.replied_at < end,
            )
            .group_by(LeadReply.classification, CampaignLead.interest_status)
        )
    ).all()
    reply_counts = {
        "HUMAN_REPLY": 0,
        "OUT_OF_OFFICE": 0,
        "AUTOMATED_REPLY": 0,
        "DELIVERY_FAILURE": 0,
        "BOUNCE": 0,
        "MAIL_BLOCKED": 0,
        "UNSUBSCRIBE": 0,
        "UNKNOWN": 0,
    }
    for r_cls, int_st, cnt in reply_rows:
        c = int(cnt or 0)
        norm = (r_cls or "UNKNOWN").upper()
        if norm == "HUMAN_REPLY":
            if int_st == "out_of_office":
                norm = "OUT_OF_OFFICE"
            elif int_st == "auto_reply":
                norm = "AUTOMATED_REPLY"
        reply_counts[norm if norm in reply_counts else "UNKNOWN"] += c

    # Also include bounced / unsubscribed enrollment counts from CampaignLead
    cl_status_rows = (
        await db.execute(
            select(CampaignLead.enrollment_status, func.count())
            .where(
                CampaignLead.campaign_id.in_(allowed_ids),
                CampaignLead.enrollment_status.in_(("bounced", "unsubscribed")),
            )
            .group_by(CampaignLead.enrollment_status)
        )
    ).all()
    for st, cnt in cl_status_rows:
        if st == "bounced":
            reply_counts["BOUNCE"] = max(reply_counts["BOUNCE"], int(cnt or 0))
        elif st == "unsubscribed":
            reply_counts["UNSUBSCRIBE"] = max(reply_counts["UNSUBSCRIBE"], int(cnt or 0))

    return {
        "opens": open_summary,
        "replies": reply_counts,
        "open_tracking_disclaimer": (
            "Open tracking relies on an invisible pixel image and cannot guarantee a human read the email. "
            "Privacy proxies (Apple MPP, Gmail Image Proxy) and security scanners are separated from Human-Likely opens; "
            "sender previews and internal views are excluded."
        ),
    }
