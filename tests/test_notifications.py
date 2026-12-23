"""Tests for app.notifications — event labelling and inbox resolution.

Covers issue #3: the ``token_expired`` notification used to claim "OAuth token
expired" for SMTP auth failures and to show "an inbox" when callers only passed
``inbox_id``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models import Inbox, Notification, User
from app.notifications import build_notification, dispatch_notification


# ---------------------------------------------------------------------------
# build_notification — event labelling
# ---------------------------------------------------------------------------


def test_token_expired_labels_smtp_auth_failure():
    info = build_notification(
        "token_expired",
        {
            "inbox_id": 1,
            "inbox_email": "relay@example.com",
            "provider": "smtp",
            "error_type": "auth_failed",
            "error": "535 Authentication failed",
        },
    )
    assert "SMTP" in info["title"]
    assert "relay@example.com" in info["title"]
    assert "OAuth" not in info["title"]


def test_token_expired_labels_oauth_refresh_failure():
    info = build_notification(
        "token_expired",
        {
            "inbox_id": 1,
            "inbox_email": "gmail@example.com",
            "provider": "gmail",
            "error_type": "oauth_refresh_failed",
        },
    )
    assert info["title"].startswith("OAuth token expired")
    assert "gmail@example.com" in info["title"]


def test_token_expired_labels_imap_auth_failure():
    info = build_notification(
        "token_expired",
        {
            "inbox_email": "relay@example.com",
            "provider": "smtp",
            "error_type": "imap_auth_failed",
        },
    )
    assert "IMAP" in info["title"]
    assert "relay@example.com" in info["title"]


def test_token_expired_labels_imap_sync_failure():
    info = build_notification(
        "token_expired",
        {
            "inbox_email": "relay@example.com",
            "provider": "smtp",
            "error_type": "imap_sync_failed",
        },
    )
    assert "sync failed" in info["title"].lower()
    assert "OAuth" not in info["title"]


# ---------------------------------------------------------------------------
# dispatch_notification — inbox email resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatch_suppresses_noisy_events_and_allows_high_signal(session):
    """Technical events (token_expired, email.sent, rate_limit) must NOT clutter the
    in-app bell, whereas high-signal events (email.opened, lead.replied,
    campaign.started, campaign.completed) persist with deduplication & priority."""
    from app.models import Campaign, EmailNotificationConfig, Lead

    inbox = Inbox(email="resolved@example.com", provider="smtp")
    session.add(inbox)
    user = User(username="owner", email="owner@example.com", password_hash="x", is_active=True)
    session.add(user)
    await session.flush()

    lead = Lead(email="alice@acme.com", name="Alice", owner_id=user.id)
    campaign = Campaign(name="Q4 Outbound", owner_id=user.id)
    session.add_all([lead, campaign])
    await session.flush()

    # 1. Noisy technical events do NOT create in-app rows (still enrich email payload).
    sent_emails = []
    cfg = EmailNotificationConfig(user_id=user.id, enabled=True, events=["token_expired"])
    session.add(cfg)
    await session.flush()

    async def fake_send(db, u, c, title, body):
        sent_emails.append((title, body))
        return True

    import app.notifications as notif_mod
    orig_send = notif_mod._send_notification_for_user
    notif_mod._send_notification_for_user = fake_send
    try:
        await dispatch_notification(
            session,
            "token_expired",
            {"inbox_id": inbox.id, "user_id": user.id, "provider": "smtp", "error_type": "auth_failed"},
        )
        await dispatch_notification(
            session,
            "email.sent",
            {"campaign_id": campaign.id, "lead_id": lead.id, "user_id": user.id},
        )
    finally:
        notif_mod._send_notification_for_user = orig_send

    assert sent_emails and "resolved@example.com" in sent_emails[0][0]
    noisy_rows = (
        await session.execute(select(Notification).where(Notification.user_id == user.id))
    ).scalars().all()
    assert noisy_rows == []

    # 2. High-signal events persist and deduplicate cleanly.
    await dispatch_notification(session, "campaign.started", {"campaign_id": campaign.id})
    await dispatch_notification(session, "campaign.started", {"campaign_id": campaign.id})
    await dispatch_notification(
        session, "email.opened", {"email_log_id": 42, "lead_id": lead.id, "campaign_id": campaign.id}
    )
    await dispatch_notification(
        session, "email.opened", {"email_log_id": 42, "lead_id": lead.id, "campaign_id": campaign.id}
    )
    await dispatch_notification(
        session,
        "lead.replied",
        {"reply_id": 99, "lead_id": lead.id, "campaign_id": campaign.id},
    )
    await dispatch_notification(session, "campaign.completed", {"campaign_id": campaign.id, "max_seq_pos": 2})
    await session.flush()

    rows = (
        await session.execute(
            select(Notification).where(Notification.user_id == user.id).order_by(Notification.id)
        )
    ).scalars().all()
    assert [r.event_type for r in rows] == [
        "campaign.started",
        "email.opened",
        "lead.replied",
        "campaign.completed",
    ]
    opened = rows[1]
    assert "alice@acme.com" in opened.title
    assert "Q4 Outbound" in opened.message
    replied = rows[2]
    assert replied.priority == "high"
    assert "Alice (alice@acme.com)" in replied.title
