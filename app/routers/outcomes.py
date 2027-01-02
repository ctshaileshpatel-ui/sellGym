"""Prompt 2 API: Public scanner-safe outcome confirmation + tenant dashboard."""
from __future__ import annotations

import html as _html
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.database import get_db
from app.models import OutcomeEvent, OutcomeToken, OwnerFollowUpTask, User
from app.outcomes import (
    ACTION_META,
    confirm_outcome_token,
    hash_outcome_token,
    is_outcome_buttons_enabled,
)
from app.rate_limit import limiter
from app.time import utcnow

public_router = APIRouter(tags=["outcomes-public"])
router = APIRouter(prefix="/api/outcomes", tags=["outcomes"])


def _page_shell(title: str, body_html: str) -> str:
    """Minimal mobile-friendly page that exposes ZERO contact or tenant PII."""
    safe_title = _html.escape(title)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{safe_title}</title>
</head>
<body style="font-family:Arial,Helvetica,sans-serif;background:#F4F6FB;margin:0;padding:32px 16px;color:#0F172A;">
  <div style="max-width:440px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:16px;padding:28px 24px;box-shadow:0 4px 16px rgba(6,32,86,0.06);text-align:center;">
    {body_html}
  </div>
  <p style="max-width:440px;margin:14px auto 0;text-align:center;font-size:11px;color:#64748B;">
    Want one-click follow-ups for your own clients? <a href="https://www.sellgym.in/?utm_source=outcome_page" target="_blank" rel="noopener noreferrer" style="color:#062056;font-weight:700;text-decoration:underline;">Try sellGym free</a>
  </p>
</body>
</html>"""


@public_router.get("/a/{token}", include_in_schema=False)
@limiter.limit("30/minute")
async def outcome_confirm_page(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Scanner-safe GET confirmation page — mutates NOTHING and leaks ZERO PII."""
    tok_hash = hash_outcome_token(token)
    tok_row = (
        await db.execute(select(OutcomeToken).where(OutcomeToken.token_hash == tok_hash))
    ).scalar_one_or_none()
    if tok_row is None:
        return Response(
            content=_page_shell("Invalid Link", "<h1 style='color:#062056;font-size:20px;margin:0 0 8px;'>Invalid link</h1><p style='color:#475569;font-size:14px;'>This response link is not valid.</p>"),
            media_type="text/html",
            status_code=404,
            headers={"Cache-Control": "no-store"},
        )
    if tok_row.expires_at < utcnow():
        return Response(
            content=_page_shell("Link Expired", "<h1 style='color:#062056;font-size:20px;margin:0 0 8px;'>Link expired</h1><p style='color:#475569;font-size:14px;'>Please reply directly to the email instead.</p>"),
            media_type="text/html",
            status_code=410,
            headers={"Cache-Control": "no-store"},
        )

    _set_name, label = ACTION_META.get(tok_row.action_key, ("", "Confirm Response"))
    safe_label = _html.escape(label)
    safe_tok = _html.escape(token, quote=True)
    body = f"""
    <h1 style="font-size:20px;color:#062056;margin:0 0 10px;">Confirm your response</h1>
    <p style="font-size:14px;line-height:1.5;color:#475569;margin:0 0 22px;">
      Click below to confirm: <strong>{safe_label}</strong>.
    </p>
    <form method="POST" action="/a/{safe_tok}">
      <button type="submit" style="width:100%;padding:13px 18px;border:0;border-radius:10px;background:#062056;color:#FFFFFF;font-size:14px;font-weight:700;cursor:pointer;">
        Confirm: {safe_label}
      </button>
    </form>
    """
    return Response(
        content=_page_shell("Confirm Response", body),
        media_type="text/html",
        status_code=200,
        headers={"Cache-Control": "no-store"},
    )


@public_router.post("/a/{token}", include_in_schema=False)
@limiter.limit("20/minute")
async def outcome_confirm_submit(
    request: Request,
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Explicit POST records the outcome idempotently (unsubscribe always wins)."""
    res = await confirm_outcome_token(db, token)
    msg = _html.escape(res.get("message") or "")
    label = _html.escape(res.get("label") or "Response")
    title = "Response recorded" if res.get("ok") else "Unable to record response"
    body = (
        f"<h1 style='font-size:20px;color:#062056;margin:0 0 10px;'>{title}</h1>"
        f"<p style='font-size:14px;line-height:1.5;color:#475569;margin:0;'>"
        f"<strong>{label}</strong><br />{msg}</p>"
    )
    return Response(
        content=_page_shell(title, body),
        media_type="text/html",
        status_code=int(res.get("status_code") or 200),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/summary")
async def outcomes_summary(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Tenant-scoped outcome dashboard counts (reported_paid strictly separate from confirmed)."""
    rows = (
        await db.execute(
            select(OutcomeEvent.action_key, OutcomeEvent.verification_state, func.count(OutcomeEvent.id))
            .where(OutcomeEvent.owner_id == user.id)
            .group_by(OutcomeEvent.action_key, OutcomeEvent.verification_state)
        )
    ).all()

    by_action: dict[str, int] = {}
    reported_paid = 0
    confirmed_paid = 0
    rejected_paid = 0
    for action_key, vstate, cnt in rows:
        n = int(cnt or 0)
        by_action[action_key] = by_action.get(action_key, 0) + n
        if action_key == "reported_paid":
            if vstate == "confirmed":
                confirmed_paid += n
            elif vstate == "rejected":
                rejected_paid += n
            else:
                reported_paid += n

    events = (
        await db.execute(
            select(OutcomeEvent)
            .where(OutcomeEvent.owner_id == user.id)
            .order_by(desc(OutcomeEvent.created_at))
            .limit(50)
        )
    ).scalars().all()
    tasks = (
        await db.execute(
            select(OwnerFollowUpTask)
            .where(OwnerFollowUpTask.owner_id == user.id)
            .order_by(desc(OwnerFollowUpTask.created_at))
            .limit(50)
        )
    ).scalars().all()

    return {
        "enabled": is_outcome_buttons_enabled(),
        "counts": by_action,
        "payment_verification": {
            "reported_paid_pending": reported_paid,
            "confirmed_paid": confirmed_paid,
            "rejected_paid": rejected_paid,
            "note": "Reported paid is a recipient claim only — never counted as verified revenue until confirmed.",
        },
        "recent_events": [
            {
                "id": e.id,
                "lead_id": e.lead_id,
                "campaign_id": e.campaign_id,
                "action_set": e.action_set,
                "action_key": e.action_key,
                "label": ACTION_META.get(e.action_key, ("", e.action_key))[1],
                "verification_state": e.verification_state,
                "scheduled_draft_date": e.scheduled_draft_date,
                "created_at": e.created_at.isoformat() + "Z" if e.created_at else None,
            }
            for e in events
        ],
        "tasks": [
            {
                "id": t.id,
                "lead_id": t.lead_id,
                "campaign_id": t.campaign_id,
                "task_type": t.task_type,
                "status": t.status,
                "title": t.title,
                "details": t.details,
                "due_date": t.due_date,
                "timezone": t.timezone,
                "invoice_ref": t.invoice_ref,
                "created_at": t.created_at.isoformat() + "Z" if t.created_at else None,
            }
            for t in tasks
        ],
    }


class ReviewOutcomeBody(BaseModel):
    decision: Literal["confirmed", "rejected"]
    note: Optional[str] = None


@router.post("/events/{event_id}/review")
async def review_reported_outcome(
    event_id: int,
    payload: ReviewOutcomeBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ev = (await db.execute(select(OutcomeEvent).where(OutcomeEvent.id == event_id))).scalar_one_or_none()
    ensure_owner(ev, user, "Outcome event not found")
    ev.verification_state = payload.decision
    ev.note = (payload.note or "")[:500] or ev.note
    ev.owner_reviewed_at = utcnow()
    ev.owner_reviewed_by_id = user.id
    await db.commit()
    return {"ok": True, "id": ev.id, "verification_state": ev.verification_state}


class TaskStatusBody(BaseModel):
    status: Literal["open", "completed", "dismissed"]


@router.patch("/tasks/{task_id}")
async def update_owner_task(
    task_id: int,
    payload: TaskStatusBody,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    task = (await db.execute(select(OwnerFollowUpTask).where(OwnerFollowUpTask.id == task_id))).scalar_one_or_none()
    ensure_owner(task, user, "Task not found")
    task.status = payload.status
    if payload.status == "completed":
        task.completed_at = utcnow()
    await db.commit()
    return {"ok": True, "id": task.id, "status": task.status}


class ReplyActionSuggestBody(BaseModel):
    reply_text: str = ""
    sender_email: str = ""
    classification: str = "HUMAN_REPLY"


@router.post("/reply-action-card")
async def suggest_reply_action_endpoint(
    payload: ReplyActionSuggestBody,
    _user: User = Depends(get_current_user),
):
    """Prompt 3: Deterministic Reply-to-Action Card suggestion (zero AI, draft-only)."""
    from app.reply_actions import is_reply_action_cards_enabled, suggest_reply_action_card

    if not is_reply_action_cards_enabled():
        return {"enabled": False, "card": None}
    if (payload.classification or "").upper() != "HUMAN_REPLY":
        return {"enabled": True, "card": None}
    return {
        "enabled": True,
        "card": suggest_reply_action_card(payload.reply_text, sender_email=payload.sender_email),
    }
