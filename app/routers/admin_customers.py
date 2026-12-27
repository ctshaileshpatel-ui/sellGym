"""Super Admin Customer Management API routes (strictly RBAC-restricted & audited)."""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.activity_log import record_admin_audit, record_user_activity
from app.auth import is_super_admin, require_admin
from app.billing import (
    compute_billing_snapshot,
    count_user_inboxes,
    ensure_user_billing_defaults,
    format_usd_cents,
    get_plan_display_name,
    get_receipt_raw_token,
    get_user_usage_counters,
)
from app.database import get_db
from app.email_automation import enqueue_lifecycle_email
from app.gmail_tokens import derive_gmail_connection_state
from app.models import (
    AdminAuditLog,
    BillingReminder,
    Campaign,
    CampaignLead,
    CustomerEmailDelivery,
    EmailLog,
    GmailAccount,
    HttpEmailAccount,
    Inbox,
    LeadReply,
    Notification,
    Office365Account,
    PasswordResetToken,
    Payment,
    PaymentReceipt,
    SmtpAccount,
    User,
    UserActivityEvent,
)
from app.transactional_email import (
    get_trusted_base_url,
    missing_smtp_config_keys,
    send_password_reset_email,
)

log = logging.getLogger("quickly.admin_customers")

router = APIRouter(prefix="/api/admin/customers", tags=["admin-customers"])


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt is not None else None


def _parse_date(raw: str | None) -> datetime | None:
    val = (raw or "").strip()
    if not val:
        return None
    try:
        if len(val) == 10:
            return datetime.strptime(val, "%Y-%m-%d")
        return datetime.fromisoformat(val.replace("Z", ""))
    except ValueError:
        return None


def _customer_stage(user: User, now: datetime) -> str:
    if is_super_admin(user):
        return "admin_unlimited"
    tier = (getattr(user, "plan_tier", "trial") or "trial").lower()
    exp = getattr(user, "plan_expires_at", None)
    if tier == "expired" or (exp is not None and now > exp):
        return "expired"
    if tier in ("solo_monthly", "solo_yearly", "agency_monthly", "agency_yearly", "monthly", "yearly", "mega_3yr"):
        return "paid"
    return "trial"


class AdminActionNoteRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.get("")
async def list_customers(
    search: str = Query("", max_length=200),
    subscription: str = Query("all"),
    status: str = Query("all"),
    stage: str = Query("all"),
    registered_from: str = Query(""),
    registered_to: str = Query(""),
    sort_by: str = Query("last_login_at"),
    sort_dir: str = Query("desc"),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Paginated, filterable customer directory for Super Admin."""
    now = time_provider.utcnow()
    q = select(User)

    s = (search or "").strip()
    if s:
        like = f"%{s.lower()}%"
        conds = [
            func.lower(User.email).like(like),
            func.lower(User.username).like(like),
            func.lower(func.coalesce(User.full_name, "")).like(like),
        ]
        if s.isdigit():
            conds.append(User.id == int(s))
        q = q.where(or_(*conds))

    sub_f = (subscription or "all").strip().lower()
    if sub_f != "all":
        q = q.where(func.lower(User.plan_tier) == sub_f)

    st_f = (status or "all").strip().lower()
    if st_f == "active":
        q = q.where(User.is_active.is_(True))
    elif st_f == "inactive":
        q = q.where(User.is_active.is_(False))

    dt_from = _parse_date(registered_from)
    dt_to = _parse_date(registered_to)
    if dt_from is not None:
        q = q.where(User.created_at >= dt_from)
    if dt_to is not None:
        q = q.where(User.created_at < dt_to + timedelta(days=1))

    users = list((await db.execute(q.order_by(User.id.asc()))).scalars().all())

    stage_f = (stage or "all").strip().lower()
    if stage_f in ("trial", "paid", "expired", "admin_unlimited"):
        users = [u for u in users if _customer_stage(u, now) == stage_f]

    user_ids = [u.id for u in users]

    pay_agg: dict[int, tuple[int, int]] = {}
    camp_agg: dict[int, int] = {}
    gmail_map: dict[int, list[dict[str, Any]]] = {}

    if user_ids:
        pay_rows = (
            await db.execute(
                select(
                    Payment.user_id,
                    func.coalesce(func.sum(Payment.amount_usd_cents), 0),
                    func.count(Payment.id),
                )
                .where(Payment.user_id.in_(user_ids), Payment.status == "captured")
                .group_by(Payment.user_id)
            )
        ).all()
        pay_agg = {int(uid): (int(cents or 0), int(cnt or 0)) for uid, cents, cnt in pay_rows}

        camp_rows = (
            await db.execute(
                select(Campaign.owner_id, func.count(Campaign.id))
                .where(Campaign.owner_id.in_(user_ids))
                .group_by(Campaign.owner_id)
            )
        ).all()
        camp_agg = {int(uid): int(cnt or 0) for uid, cnt in camp_rows if uid is not None}

        ga_rows = (
            await db.execute(
                select(GmailAccount, Inbox)
                .join(Inbox, GmailAccount.inbox_id == Inbox.id)
                .where(Inbox.owner_id.in_(user_ids), Inbox.is_deleted.isnot(True))
            )
        ).all()
        for ga, inbox in ga_rows:
            if inbox.owner_id is None:
                continue
            st = derive_gmail_connection_state(ga)
            gmail_map.setdefault(int(inbox.owner_id), []).append({
                "inbox_id": inbox.id,
                "email": ga.google_email,
                "connection_status": st["connection_status"],
                "connection_label": st["connection_label"],
                "severity": st["severity"],
                "reason": st["reason"],
            })

    items: list[dict[str, Any]] = []
    for u in users:
        ensure_user_billing_defaults(u, now)
        snap = compute_billing_snapshot(u, 0, now)
        paid_cents, paid_count = pay_agg.get(u.id, (0, 0))
        g_list = gmail_map.get(u.id, [])
        worst_severity = "none"
        worst_label = "No Gmail"
        if g_list:
            if any(x["severity"] == "error" for x in g_list):
                worst_severity = "error"
                worst_label = next(x["connection_label"] for x in g_list if x["severity"] == "error")
            elif any(x["severity"] == "warning" for x in g_list):
                worst_severity = "warning"
                worst_label = next(x["connection_label"] for x in g_list if x["severity"] == "warning")
            else:
                worst_severity = "ok"
                worst_label = "Connected"

        cust_stage = _customer_stage(u, now)
        items.append({
            "id": u.id,
            "full_name": (getattr(u, "full_name", None) or u.username or "").strip(),
            "username": u.username,
            "email": u.email,
            "is_super_admin": is_super_admin(u),
            "created_at": _iso(u.created_at),
            "last_login_at": _iso(getattr(u, "last_login_at", None)),
            "last_activity_at": _iso(getattr(u, "last_activity_at", None)),
            "account_status": "active" if u.is_active else "suspended",
            "is_active": bool(u.is_active),
            "plan_tier": snap["plan_tier"],
            "plan_name": snap["plan_name"],
            "customer_stage": cust_stage,
            "trial_status": (
                "active" if cust_stage == "trial" else ("expired" if snap["is_expired"] else "converted")
            ),
            "plan_started_at": _iso(u.plan_started_at),
            "plan_expires_at": _iso(u.plan_expires_at),
            "days_remaining": snap["days_remaining"],
            "total_payments_cents": paid_cents,
            "total_payments_display": format_usd_cents(paid_cents),
            "payments_count": paid_count,
            "total_campaigns": camp_agg.get(u.id, 0),
            "connected_gmail_count": len(g_list),
            "gmail_health_severity": worst_severity,
            "gmail_health_label": worst_label,
        })

    reverse = (sort_dir or "desc").lower() != "asc"
    key_name = (sort_by or "last_login_at").strip()
    if key_name == "total_payments_cents":
        items.sort(key=lambda r: (r["total_payments_cents"], r["id"]), reverse=reverse)
    elif key_name == "created_at":
        items.sort(key=lambda r: (r["created_at"] or "", r["id"]), reverse=reverse)
    else:
        # Sort by last_login_at with non-null logins sorted naturally and nulls pushed to the end on desc
        items.sort(
            key=lambda r: (
                0 if (reverse and r["last_login_at"] is None) else (2 if (not reverse and r["last_login_at"] is None) else 1),
                r["last_login_at"] or "",
                r["created_at"] or "",
                r["id"],
            ),
            reverse=reverse,
        )

    total = len(items)
    total_pages = max(1, (total + page_size - 1) // page_size)
    offset = (page - 1) * page_size
    page_items = items[offset : offset + page_size]

    return {
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "summary": {
            "total_customers": len(items),
            "active_accounts": sum(1 for x in items if x["is_active"]),
            "suspended_accounts": sum(1 for x in items if not x["is_active"]),
            "trial_customers": sum(1 for x in items if x["customer_stage"] == "trial"),
            "paid_customers": sum(1 for x in items if x["customer_stage"] == "paid"),
            "expired_customers": sum(1 for x in items if x["customer_stage"] == "expired"),
            "gmail_issues_customers": sum(1 for x in items if x["gmail_health_severity"] == "error"),
        },
    }


@router.get("/{user_id}")
async def get_customer_detail(
    user_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Return full 8-tab Super Admin customer profile (zero secrets/tokens exposed)."""
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")

    now = time_provider.utcnow()
    ensure_user_billing_defaults(user, now)
    billing_snap = await get_user_usage_counters(db, user, now)

    # Activity events
    events = list(
        (
            await db.execute(
                select(UserActivityEvent)
                .where(UserActivityEvent.user_id == user.id)
                .order_by(desc(UserActivityEvent.created_at), desc(UserActivityEvent.id))
                .limit(100)
            )
        ).scalars().all()
    )
    failed_logins = sum(1 for e in events if e.event_type == "login_failed")
    password_resets = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "ip_address": e.ip_address,
            "created_at": _iso(e.created_at),
        }
        for e in events
        if e.event_type in ("password_reset_requested", "password_reset_completed", "password_changed")
    ]
    login_history = [
        {
            "id": e.id,
            "event_type": e.event_type,
            "auth_method": e.auth_method,
            "ip_address": e.ip_address,
            "user_agent": e.user_agent,
            "created_at": _iso(e.created_at),
        }
        for e in events
    ]

    # Payments & receipts
    pay_rows = (
        await db.execute(
            select(Payment, PaymentReceipt)
            .outerjoin(PaymentReceipt, PaymentReceipt.payment_id == Payment.id)
            .where(Payment.user_id == user.id)
            .order_by(desc(Payment.created_at), desc(Payment.id))
        )
    ).all()
    payment_history = []
    for p, r in pay_rows:
        raw_tok = get_receipt_raw_token(r)
        st = str(p.status or "").lower()
        v_status = ("VALID" if st == "captured" else "REFUNDED" if st == "refunded" else "INVALID") if r else "UNVERIFIED"
        payment_history.append({
            "id": p.id,
            "plan_tier": p.plan_tier,
            "plan_name": get_plan_display_name(p.plan_tier),
            "amount_usd_cents": p.amount_usd_cents,
            "amount_display": format_usd_cents(p.amount_usd_cents),
            "currency": p.currency,
            "status": p.status,
            "verification_status": v_status,
            "razorpay_order_id": p.razorpay_order_id,
            "razorpay_payment_id": p.razorpay_payment_id,
            "billing_period_start": _iso(p.billing_period_start),
            "billing_period_end": _iso(p.billing_period_end),
            "created_at": _iso(p.created_at),
            "receipt_number": r.receipt_number if r else None,
            "receipt_created_at": _iso(r.issued_at) if r else None,
            "verification_token": raw_tok,
            "verify_url": f"/verify/receipt/{raw_tok}" if raw_tok else None,
            "pdf_url": f"/api/admin/billing/payments/{p.id}/pdf" if r else None,
        })
    total_paid_cents = sum(p.amount_usd_cents for p, _ in pay_rows if p.status == "captured")

    reminders_sent = [
        {"reminder_type": r.reminder_type, "sent_at": _iso(r.sent_at)}
        for r in (
            await db.execute(
                select(BillingReminder)
                .where(BillingReminder.user_id == user.id)
                .order_by(desc(BillingReminder.sent_at))
            )
        ).scalars().all()
    ]

    # Campaigns (counts only — no customer prospect body/PII)
    campaigns = list(
        (
            await db.execute(
                select(Campaign).where(Campaign.owner_id == user.id).order_by(desc(Campaign.created_at))
            )
        ).scalars().all()
    )
    camp_ids = [c.id for c in campaigns]
    leads_by_camp: dict[int, int] = {}
    sent_by_camp: dict[int, int] = {}
    replies_by_camp: dict[int, int] = {}
    if camp_ids:
        for cid, cnt in (
            await db.execute(
                select(CampaignLead.campaign_id, func.count())
                .where(CampaignLead.campaign_id.in_(camp_ids))
                .group_by(CampaignLead.campaign_id)
            )
        ).all():
            leads_by_camp[int(cid)] = int(cnt or 0)
        for cid, cnt in (
            await db.execute(
                select(EmailLog.campaign_id, func.count())
                .where(EmailLog.campaign_id.in_(camp_ids))
                .group_by(EmailLog.campaign_id)
            )
        ).all():
            sent_by_camp[int(cid)] = int(cnt or 0)
        for cid, cnt in (
            await db.execute(
                select(LeadReply.campaign_id, func.count())
                .where(LeadReply.campaign_id.in_(camp_ids))
                .group_by(LeadReply.campaign_id)
            )
        ).all():
            replies_by_camp[int(cid)] = int(cnt or 0)

    campaign_activity = [
        {
            "id": c.id,
            "name": c.name,
            "status": getattr(c, "status", "paused" if c.paused else "active"),
            "paused": bool(c.paused),
            "leads_count": leads_by_camp.get(c.id, 0),
            "sent_count": sent_by_camp.get(c.id, 0),
            "replies_count": replies_by_camp.get(c.id, 0),
            "created_at": _iso(c.created_at),
        }
        for c in campaigns
    ]

    # Connected email accounts (strictly metadata & health — NEVER tokens or passwords)
    inboxes = list(
        (
            await db.execute(
                select(Inbox).where(Inbox.owner_id == user.id, Inbox.is_deleted.isnot(True)).order_by(Inbox.id)
            )
        ).scalars().all()
    )
    inbox_ids = [i.id for i in inboxes]
    ga_by_inbox: dict[int, GmailAccount] = {}
    o365_by_inbox: dict[int, Office365Account] = {}
    smtp_by_inbox: dict[int, SmtpAccount] = {}
    http_by_inbox: dict[int, HttpEmailAccount] = {}
    if inbox_ids:
        for ga in (await db.execute(select(GmailAccount).where(GmailAccount.inbox_id.in_(inbox_ids)))).scalars().all():
            ga_by_inbox[ga.inbox_id] = ga
        for oa in (await db.execute(select(Office365Account).where(Office365Account.inbox_id.in_(inbox_ids)))).scalars().all():
            o365_by_inbox[oa.inbox_id] = oa
        for sa in (await db.execute(select(SmtpAccount).where(SmtpAccount.inbox_id.in_(inbox_ids)))).scalars().all():
            smtp_by_inbox[sa.inbox_id] = sa
        for ha in (await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id.in_(inbox_ids)))).scalars().all():
            http_by_inbox[ha.inbox_id] = ha

    connected_email_accounts = []
    for inb in inboxes:
        item: dict[str, Any] = {
            "inbox_id": inb.id,
            "email": inb.email,
            "display_name": inb.display_name,
            "provider": inb.provider,
            "paused": bool(inb.paused),
            "max_emails_per_day": inb.max_emails_per_day,
            "created_at": _iso(inb.created_at),
            "connection_status": "active" if not inb.paused else "paused",
            "connection_label": "Active" if not inb.paused else "Paused",
            "reason": "",
        }
        if inb.provider == "gmail" and inb.id in ga_by_inbox:
            ga = ga_by_inbox[inb.id]
            st = derive_gmail_connection_state(ga)
            item.update({
                "connection_status": st["connection_status"],
                "connection_label": st["connection_label"],
                "severity": st["severity"],
                "reason": st["reason"],
                "last_refresh_at": st["last_refresh_at"],
                "last_error": st["last_error"],
                "last_error_code": st["last_error_code"],
                "token_expiry": _iso(ga.token_expiry),
                "has_refresh_token": bool(ga.refresh_token),
            })
        elif inb.provider == "smtp" and inb.id in smtp_by_inbox:
            sa = smtp_by_inbox[inb.id]
            item.update({
                "connection_status": "failing" if sa.last_send_error else ("connected" if sa.last_test_ok else "unknown"),
                "connection_label": "Failing" if sa.last_send_error else ("Healthy" if sa.last_test_ok else "Unverified"),
                "reason": sa.last_send_error or "",
            })
        elif inb.provider == "office365" and inb.id in o365_by_inbox:
            oa = o365_by_inbox[inb.id]
            exp_ok = oa.token_expiry and oa.token_expiry > now
            item.update({
                "connection_status": "connected" if exp_ok else "reauth_required",
                "connection_label": "Connected" if exp_ok else "Expired",
                "token_expiry": _iso(oa.token_expiry),
            })
        elif inb.provider == "http_api" and inb.id in http_by_inbox:
            ha = http_by_inbox[inb.id]
            item.update({
                "connection_status": "connected" if ha.last_test_ok else "unknown",
                "connection_label": f"HTTP ({ha.provider_type})",
                "reason": ha.last_send_error or ha.last_test_error or "",
            })
        connected_email_accounts.append(item)

    # Recent notifications (metadata only)
    notif_rows = list(
        (
            await db.execute(
                select(Notification)
                .where(Notification.user_id == user.id)
                .order_by(desc(Notification.created_at))
                .limit(50)
            )
        ).scalars().all()
    )
    notifications = [
        {
            "id": n.id,
            "event_type": n.event_type,
            "title": n.title,
            "read": n.read_at is not None,
            "created_at": _iso(n.created_at),
        }
        for n in notif_rows
    ]

    # Audit logs + customer email automation deliveries (support history)
    audit_rows = list(
        (
            await db.execute(
                select(AdminAuditLog)
                .where(AdminAuditLog.target_user_id == user.id)
                .order_by(desc(AdminAuditLog.created_at), desc(AdminAuditLog.id))
                .limit(100)
            )
        ).scalars().all()
    )
    deliveries = list(
        (
            await db.execute(
                select(CustomerEmailDelivery)
                .where(CustomerEmailDelivery.user_id == user.id)
                .order_by(desc(CustomerEmailDelivery.created_at), desc(CustomerEmailDelivery.id))
                .limit(50)
            )
        ).scalars().all()
    )
    support_history = {
        "admin_actions": [
            {
                "id": a.id,
                "admin_user_id": a.admin_user_id,
                "action": a.action,
                "details": a.details_json or {},
                "ip_address": a.ip_address,
                "created_at": _iso(a.created_at),
            }
            for a in audit_rows
        ],
        "lifecycle_emails": [
            {
                "id": d.id,
                "event_key": d.event_key,
                "category": d.category,
                "subject": d.subject,
                "status": d.status,
                "provider": d.provider,
                "sent_at": _iso(d.sent_at),
                "created_at": _iso(d.created_at),
                "last_error": d.last_error,
            }
            for d in deliveries
        ],
    }

    return {
        "overview": {
            "id": user.id,
            "full_name": (getattr(user, "full_name", None) or user.username or "").strip(),
            "username": user.username,
            "email": user.email,
            "role": user.role,
            "is_super_admin": is_super_admin(user),
            "is_active": bool(user.is_active),
            "account_status": "active" if user.is_active else "suspended",
            "suspended_at": _iso(getattr(user, "suspended_at", None)),
            "creation_method": user.oauth_provider or "password",
            "created_at": _iso(user.created_at),
            "last_login_at": _iso(getattr(user, "last_login_at", None)),
            "last_activity_at": _iso(getattr(user, "last_activity_at", None)),
            "marketing_opt_in": bool(getattr(user, "marketing_opt_in", False)),
            "lifecycle_opt_in": bool(getattr(user, "lifecycle_opt_in", True)),
            "total_payments_cents": total_paid_cents,
            "total_payments_display": format_usd_cents(total_paid_cents),
            "total_campaigns": len(campaigns),
            "connected_inboxes_count": len(inboxes),
        },
        "account_activity": {
            "registration_at": _iso(user.created_at),
            "last_login_at": _iso(getattr(user, "last_login_at", None)),
            "last_activity_at": _iso(getattr(user, "last_activity_at", None)),
            "creation_method": user.oauth_provider or "password",
            "failed_login_attempts": failed_logins,
            "activation_status": "active" if user.is_active else "suspended",
            "password_reset_events": password_resets,
            "login_history": login_history,
        },
        "subscription": {
            **billing_snap,
            "reminders_sent": reminders_sent,
        },
        "payment_history": payment_history,
        "campaign_activity": campaign_activity,
        "connected_email_accounts": connected_email_accounts,
        "notifications": notifications,
        "support_history": support_history,
    }


@router.post("/{user_id}/activate")
async def admin_activate_customer(
    user_id: int,
    request: Request,
    body: AdminActionNoteRequest | None = None,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")
    user.is_active = True
    user.suspended_at = None
    reason = body.reason if body else ""
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="account_activated",
        auth_method="admin",
        request=request,
        details={"admin_id": admin.id, "reason": reason},
        user=user,
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=user.id,
        action="activate_account",
        request=request,
        details={"reason": reason},
    )
    await db.commit()
    return {"ok": True, "is_active": True, "account_status": "active"}


@router.post("/{user_id}/reactivate")
async def admin_reactivate_customer(
    user_id: int,
    request: Request,
    body: AdminActionNoteRequest | None = None,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")
    user.is_active = True
    user.suspended_at = None
    reason = body.reason if body else ""
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="account_reactivated",
        auth_method="admin",
        request=request,
        details={"admin_id": admin.id, "reason": reason},
        user=user,
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=user.id,
        action="reactivate_account",
        request=request,
        details={"reason": reason},
    )
    await db.commit()
    return {"ok": True, "is_active": True, "account_status": "active"}


@router.post("/{user_id}/suspend")
async def admin_suspend_customer(
    user_id: int,
    request: Request,
    body: AdminActionNoteRequest | None = None,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")
    if user.id == admin.id or is_super_admin(user):
        raise HTTPException(400, "Cannot suspend a Super Admin account.")
    now = time_provider.utcnow()
    user.is_active = False
    user.suspended_at = now
    # Invalidate active JWT sessions immediately on suspension.
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    reason = body.reason if body else ""
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="account_suspended",
        auth_method="admin",
        request=request,
        details={"admin_id": admin.id, "reason": reason},
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=user.id,
        action="suspend_account",
        request=request,
        details={"reason": reason},
    )
    await db.commit()
    return {"ok": True, "is_active": False, "account_status": "suspended"}


@router.post("/{user_id}/send-password-reset")
async def admin_send_password_reset(
    user_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")
    missing_smtp = missing_smtp_config_keys(prefer_auth=True)
    if missing_smtp:
        raise HTTPException(503, f"Transactional email is not configured ({', '.join(missing_smtp)}).")

    now = time_provider.utcnow()
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    await db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=token_hash,
            expires_at=now + timedelta(minutes=20),
            created_at=now,
        )
    )
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="password_reset_requested",
        auth_method="admin",
        request=request,
        details={"triggered_by_admin_id": admin.id},
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=user.id,
        action="send_password_reset",
        request=request,
        details={},
    )
    await db.commit()

    reset_url = f"{get_trusted_base_url()}/reset-password?token={raw_token}"
    sent = await send_password_reset_email(to_email=user.email, reset_url=reset_url, expires_minutes=20)
    return {"ok": bool(sent), "detail": "Password reset email sent." if sent else "Reset token issued; SMTP delivery failed."}


@router.post("/{user_id}/resend-welcome")
async def admin_resend_welcome_email(
    user_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Customer not found")

    delivery = await enqueue_lifecycle_email(
        db,
        user=user,
        template_key="welcome",
        dedupe_key=f"welcome_admin:{user.id}:{int(time_provider.utcnow().timestamp())}",
        send_immediately=True,
    )
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="welcome_email_resent",
        auth_method="admin",
        request=request,
        details={"admin_id": admin.id, "delivery_status": getattr(delivery, "status", "skipped")},
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=user.id,
        action="resend_welcome_email",
        request=request,
        details={"delivery_id": getattr(delivery, "id", None), "status": getattr(delivery, "status", "skipped")},
    )
    await db.commit()
    return {
        "ok": delivery is not None and delivery.status == "sent",
        "status": getattr(delivery, "status", "skipped"),
        "detail": (
            "Welcome email sent."
            if (delivery and delivery.status == "sent")
            else "Welcome email queued or skipped due to suppression/provider config."
        ),
    }
