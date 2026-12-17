"""HTTP Email API inbox provider routes (Resend, Brevo, SendGrid over HTTPS)."""
from __future__ import annotations

import asyncio
import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.database import get_db
from app.models import HttpEmailAccount, Inbox, User
from app.time import utcnow

log = logging.getLogger("quickly.http_email_router")

router = APIRouter(prefix="/api/http-email", tags=["http-email"])

VALID_HTTP_PROVIDERS = {"resend", "brevo", "sendgrid"}


class HttpEmailUpsert(BaseModel):
    provider_type: str = Field(default="resend", max_length=32)
    api_key: str = Field(default="", max_length=2048)


class HttpEmailSendTestRequest(BaseModel):
    to_email: str = Field(..., min_length=3, max_length=320)


async def _get_http_inbox(db: AsyncSession, inbox_id: int, user: User) -> Inbox:
    res = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(res.scalar_one_or_none(), user, "Inbox not found")
    if (inbox.provider or "") != "http_api":
        raise HTTPException(400, f"Inbox provider is '{inbox.provider}', not 'http_api'")
    return inbox


def _to_response(acct: HttpEmailAccount) -> dict:
    return {
        "id": acct.id,
        "inbox_id": acct.inbox_id,
        "provider_type": acct.provider_type or "resend",
        "has_api_key": bool(acct.api_key),
        "last_tested_at": acct.last_tested_at.isoformat() if acct.last_tested_at else None,
        "last_test_ok": bool(acct.last_test_ok),
        "last_test_error": acct.last_test_error or "",
        "last_send_error": acct.last_send_error or "",
        "last_send_at": acct.last_send_at.isoformat() if acct.last_send_at else None,
        "health": (
            "failing"
            if (acct.last_send_error or (acct.last_tested_at and not acct.last_test_ok))
            else ("ok" if acct.last_test_ok else "unknown")
        ),
    }


@router.get("/inboxes/{inbox_id}")
async def get_http_email_account(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_http_inbox(db, inbox_id, user)
    res = await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox_id))
    acct = res.scalar_one_or_none()
    if acct is None:
        return {
            "id": None,
            "inbox_id": inbox_id,
            "provider_type": "resend",
            "has_api_key": False,
            "last_tested_at": None,
            "last_test_ok": False,
            "last_test_error": "",
            "last_send_error": "",
            "last_send_at": None,
            "health": "unknown",
        }
    return _to_response(acct)


@router.put("/inboxes/{inbox_id}")
async def upsert_http_email_account(
    inbox_id: int,
    body: HttpEmailUpsert,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_http_inbox(db, inbox_id, user)
    ptype = (body.provider_type or "resend").strip().lower()
    if ptype not in VALID_HTTP_PROVIDERS:
        raise HTTPException(422, f"Unsupported provider_type '{ptype}'. Choose resend, brevo, or sendgrid.")

    res = await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox_id))
    acct = res.scalar_one_or_none()
    if acct is None:
        if not body.api_key.strip():
            raise HTTPException(422, "API key is required")
        acct = HttpEmailAccount(
            inbox_id=inbox_id,
            provider_type=ptype,
            api_key=body.api_key.strip(),
        )
        db.add(acct)
    else:
        acct.provider_type = ptype
        if body.api_key.strip():
            acct.api_key = body.api_key.strip()
        acct.last_send_error = ""
    await db.flush()
    await db.refresh(acct)
    return _to_response(acct)


@router.post("/inboxes/{inbox_id}/test")
async def test_http_email_connection(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_http_inbox(db, inbox_id, user)
    res = await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox_id))
    acct = res.scalar_one_or_none()
    if acct is None or not (acct.api_key or "").strip():
        raise HTTPException(400, "No HTTP Email API key configured for this inbox")

    ptype = (acct.provider_type or "resend").strip().lower()
    api_key = acct.api_key.strip()
    ok = False
    error = ""

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            if ptype == "brevo":
                r = await client.get("https://api.brevo.com/v3/account", headers={"api-key": api_key})
            elif ptype == "sendgrid":
                r = await client.get(
                    "https://api.sendgrid.com/v3/user/account",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            else:
                r = await client.get(
                    "https://api.resend.com/domains",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
        if 200 <= r.status_code < 300:
            ok = True
        else:
            error = f"HTTP {r.status_code}: {r.text[:200]}"
    except Exception as exc:
        error = str(exc)[:200]

    acct.last_tested_at = utcnow()
    acct.last_test_ok = ok
    acct.last_test_error = error
    await db.flush()
    return {"ok": ok, "error": error, "provider_type": ptype}


@router.post("/inboxes/{inbox_id}/send-test")
async def send_test_http_email(
    inbox_id: int,
    body: HttpEmailSendTestRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    inbox = await _get_http_inbox(db, inbox_id, user)
    res = await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox_id))
    acct = res.scalar_one_or_none()
    if acct is None or not (acct.api_key or "").strip():
        raise HTTPException(400, "No HTTP Email API key configured for this inbox")

    from app.sender import send_email

    result = await asyncio.to_thread(
        send_email,
        to_email=body.to_email.strip(),
        subject=f"[sellGym Test] {inbox.email} is ready",
        body=(
            f"Hi!\n\nYour sellGym HTTP Email API inbox ({inbox.email}) via "
            f"{(acct.provider_type or 'resend').title()} is connected and ready to send campaigns.\n"
        ),
        from_email=inbox.email,
        from_name=inbox.display_name or "",
        is_html=False,
        provider="http_api",
        http_email_account=acct,
    )
    await db.flush()
    if not result:
        err = getattr(result, "message", None) or acct.last_send_error or "Send failed"
        return {"ok": False, "error": err}
    acct.last_test_ok = True
    acct.last_tested_at = utcnow()
    acct.last_test_error = ""
    await db.flush()
    return {"ok": True, "message_id": result.message_id}
