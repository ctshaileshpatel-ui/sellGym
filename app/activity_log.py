"""Customer authentication activity tracking and Super Admin audit logging."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.client_ip import client_ip_from_request
from app.models import AdminAuditLog, User, UserActivityEvent
from app.time import utcnow

log = logging.getLogger("quickly.activity_log")


def _extract_request_meta(request: Request | None) -> tuple[str, str]:
    if request is None:
        return "", ""
    ip = ""
    try:
        ip = (client_ip_from_request(request) or "")[:64]
    except Exception:
        ip = ""
    ua = (request.headers.get("user-agent") or "")[:500]
    return ip, ua


async def record_user_activity(
    db: AsyncSession,
    *,
    user_id: int,
    event_type: str,
    auth_method: str = "password",
    request: Request | None = None,
    details: dict[str, Any] | None = None,
    user: User | None = None,
) -> UserActivityEvent:
    """Persist a non-sensitive customer lifecycle/auth activity event."""
    now = utcnow()
    ip_address, user_agent = _extract_request_meta(request)

    if user is not None:
        user.last_activity_at = now
        if event_type in ("login_success", "oauth_login"):
            user.last_login_at = now

    ev = UserActivityEvent(
        user_id=int(user_id),
        event_type=str(event_type)[:64],
        auth_method=str(auth_method or "password")[:32],
        ip_address=ip_address,
        user_agent=user_agent,
        details_json=dict(details or {}),
        created_at=now,
    )
    db.add(ev)
    return ev


async def record_admin_audit(
    db: AsyncSession,
    *,
    admin_user_id: int | None,
    target_user_id: int | None,
    action: str,
    request: Request | None = None,
    details: dict[str, Any] | None = None,
) -> AdminAuditLog:
    """Persist an immutable Super Admin audit record."""
    ip_address, _ua = _extract_request_meta(request)
    entry = AdminAuditLog(
        admin_user_id=admin_user_id,
        target_user_id=target_user_id,
        action=str(action)[:64],
        details_json=dict(details or {}),
        ip_address=ip_address,
        created_at=utcnow(),
    )
    db.add(entry)
    return entry
