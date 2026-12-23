"""Tests for high-signal deduplicated notifications, revoked Gmail sync skipping
and safe cleanup, and consolidated campaign stats queries.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

import app.jobs as jobs_mod
import app.unibox as unibox_mod
from app.models import (
    AdminAuditLog,
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    GmailAccount,
    GmailMessage,
    GmailThread,
    Inbox,
    Lead,
    QueueSlot,
    Sequence,
    User,
)
from app.routers.campaigns import _campaign_stats_for
from app.routers.system_health import cleanup_revoked_gmail_account


class _SessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return None


@pytest.mark.asyncio
async def test_campaign_lifecycle_notifications_started_and_completed(session, monkeypatch):
    user = User(username="u1", email="u1@example.com", password_hash="x", is_active=True)
    session.add(user)
    await session.flush()

    inbox = Inbox(owner_id=user.id, email="sender@example.com", provider="gmail")
    campaign = Campaign(owner_id=user.id, name="Launch Wave", paused=False)
    session.add_all([inbox, campaign])
    await session.flush()

    seq1 = Sequence(campaign_id=campaign.id, position=0, subject="Hi", body="Hello")
    lead1 = Lead(owner_id=user.id, email="a@acme.com")
    lead2 = Lead(owner_id=user.id, email="b@acme.com")
    session.add_all([seq1, lead1, lead2])
    await session.flush()

    cl1 = CampaignLead(campaign_id=campaign.id, lead_id=lead1.id, enrollment_status="active")
    cl2 = CampaignLead(campaign_id=campaign.id, lead_id=lead2.id, enrollment_status="active")
    session.add_all([cl1, cl2])
    await session.flush()

    # Remaining slot for lead2 means campaign is NOT completed after lead1 finishes
    slot2 = QueueSlot(
        campaign_lead_id=cl2.id,
        inbox_id=inbox.id,
        sequence_index=0,
        position_in_day=0,
        scheduled_date=datetime.utcnow() + timedelta(minutes=5),
    )
    session.add(slot2)

    log1 = EmailLog(
        lead_id=lead1.id,
        campaign_id=campaign.id,
        inbox_id=inbox.id,
        sequence_index=0,
        subject="Hi",
    )
    session.add(log1)
    cl1.enrollment_status = "completed"
    await session.flush()

    emitted = []

    async def fake_webhook(db, event_type, data):
        emitted.append((event_type, data))

    monkeypatch.setattr(jobs_mod, "fire_webhook_event", fake_webhook)

    await jobs_mod._emit_campaign_lifecycle_notifications(session, campaign, log1)
    assert [e[0] for e in emitted] == ["campaign.started"]

    # Now finish lead2 and delete remaining QueueSlot -> emits campaign.completed (not started again)
    await session.delete(slot2)
    cl2.enrollment_status = "completed"
    log2 = EmailLog(
        lead_id=lead2.id,
        campaign_id=campaign.id,
        inbox_id=inbox.id,
        sequence_index=0,
        subject="Hi",
    )
    session.add(log2)
    await session.flush()

    await jobs_mod._emit_campaign_lifecycle_notifications(session, campaign, log2)
    assert [e[0] for e in emitted] == ["campaign.started", "campaign.completed"]
    assert emitted[1][1]["max_seq_pos"] == 0


@pytest.mark.asyncio
async def test_revoked_gmail_skipped_from_syncable_and_persisted_on_permanent_error(session, monkeypatch):
    user = User(username="u2", email="u2@example.com", password_hash="x", is_active=True)
    session.add(user)
    await session.flush()

    inb_ok = Inbox(owner_id=user.id, email="ok@gmail.com", provider="gmail")
    inb_revoked = Inbox(owner_id=user.id, email="rev@gmail.com", provider="gmail")
    inb_will_revoke = Inbox(owner_id=user.id, email="willrev@gmail.com", provider="gmail")
    session.add_all([inb_ok, inb_revoked, inb_will_revoke])
    await session.flush()

    ga_ok = GmailAccount(
        inbox_id=inb_ok.id,
        google_email="ok@gmail.com",
        access_token="tok-ok",
        refresh_token="ref-ok",
        scopes="https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/gmail.readonly",
        connection_status="connected",
    )
    ga_revoked = GmailAccount(
        inbox_id=inb_revoked.id,
        google_email="rev@gmail.com",
        access_token="tok-rev",
        refresh_token="ref-rev",
        scopes="https://mail.google.com/",
        connection_status="revoked",
        last_error_code="invalid_grant",
    )
    ga_will_revoke = GmailAccount(
        inbox_id=inb_will_revoke.id,
        google_email="willrev@gmail.com",
        access_token="tok-wr",
        refresh_token="ref-wr",
        scopes="https://www.googleapis.com/auth/gmail.readonly",
        connection_status="connected",
    )
    session.add_all([ga_ok, ga_revoked, ga_will_revoke])
    await session.commit()

    ok_id = int(inb_ok.id)
    revoked_id = int(inb_revoked.id)
    will_revoke_id = int(inb_will_revoke.id)

    monkeypatch.setattr(unibox_mod, "AsyncSessionLocal", lambda: _SessionCtx(session))

    syncable = await unibox_mod._syncable_inbox_ids()
    assert ok_id in syncable
    assert will_revoke_id in syncable
    assert revoked_id not in syncable

    # Background sync on already-revoked inbox returns True cleanly without invoking _sync_inbox
    called = []

    async def fake_sync_inbox(db, inbox, reason):
        called.append(inbox.id)
        if inbox.id == will_revoke_id:
            ga = (
                await db.execute(
                    select(GmailAccount).where(GmailAccount.inbox_id == inbox.id)
                )
            ).scalar_one()
            ga.connection_status = "revoked"
            ga.last_error_code = "invalid_grant"
            await db.flush()
            raise unibox_mod._PermanentGmailAuthError("invalid_grant")
        return set(), set()

    monkeypatch.setattr(unibox_mod, "_sync_inbox", fake_sync_inbox)

    res_rev = await unibox_mod._sync_single_inbox_locked(revoked_id, "scheduled")
    assert res_rev is True
    assert revoked_id not in called

    # Permanent error commits the revoked connection_status so next run skips it too
    res_new_rev = await unibox_mod._sync_single_inbox_locked(will_revoke_id, "scheduled")
    assert res_new_rev is False
    ga_wr_fresh = (
        await session.execute(
            select(GmailAccount).where(GmailAccount.inbox_id == will_revoke_id)
        )
    ).scalar_one()
    assert ga_wr_fresh.connection_status == "revoked"

    syncable_after = await unibox_mod._syncable_inbox_ids()
    assert will_revoke_id not in syncable_after


@pytest.mark.asyncio
async def test_cleanup_revoked_gmail_account_guards_dependencies_and_cleans_safely(session):
    admin = User(username="adm", email="ct.shaileshpatel@gmail.com", password_hash="x", is_active=True, is_admin=True, role="admin")
    owner = User(username="cust", email="cust@example.com", password_hash="x", is_active=True)
    session.add_all([admin, owner])
    await session.flush()

    inbox = Inbox(owner_id=owner.id, email="old@gmail.com", provider="gmail")
    session.add(inbox)
    await session.flush()

    ga = GmailAccount(
        inbox_id=inbox.id,
        google_email="old@gmail.com",
        access_token="tok",
        refresh_token="ref",
        connection_status="revoked",
    )
    session.add(ga)

    camp = Campaign(owner_id=owner.id, name="Active Camp", paused=False)
    lead = Lead(owner_id=owner.id, email="lead@example.com")
    session.add_all([camp, lead])
    await session.flush()

    ci = CampaignInbox(campaign_id=camp.id, inbox_id=inbox.id, position=0)
    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    session.add_all([ci, cl])
    await session.flush()

    slot = QueueSlot(
        campaign_lead_id=cl.id,
        inbox_id=inbox.id,
        sequence_index=0,
        position_in_day=0,
        scheduled_date=datetime.utcnow() + timedelta(hours=1),
    )
    elog = EmailLog(lead_id=lead.id, campaign_id=camp.id, inbox_id=inbox.id, sequence_index=0, subject="S")
    thr = GmailThread(inbox_id=inbox.id, thread_id="t1")
    msg = GmailMessage(inbox_id=inbox.id, message_id="m1", thread_id="t1", snippet="S")
    session.add_all([slot, elog, thr, msg])
    await session.commit()

    # Refuses while active campaign + pending slot exist
    with pytest.raises(HTTPException) as exc_info:
        await cleanup_revoked_gmail_account(ga.id, force=False, db=session, admin=admin)
    assert exc_info.value.status_code == 409

    # Pause campaign and clear slot -> safe cleanup succeeds
    camp.paused = True
    await session.delete(slot)
    await session.commit()

    out = await cleanup_revoked_gmail_account(ga.id, force=False, db=session, admin=admin)
    assert out["ok"] is True
    assert out["deleted_messages"] == 1
    assert out["deleted_threads"] == 1
    assert out["preserved_email_logs"] == 1

    await session.refresh(inbox)
    assert inbox.is_deleted is True
    assert inbox.paused is True
    assert await session.get(GmailAccount, ga.id) is None
    assert await session.get(EmailLog, elog.id) is not None
    audit_count = await session.scalar(select(func.count(AdminAuditLog.id)))
    assert audit_count == 1


@pytest.mark.asyncio
async def test_campaign_stats_consolidated_queries_exact(session):
    user = User(username="stats", email="stats@example.com", password_hash="x", is_active=True)
    session.add(user)
    await session.flush()

    inbox = Inbox(owner_id=user.id, email="s@example.com", provider="gmail")
    camp = Campaign(owner_id=user.id, name="Stats Camp", paused=False)
    session.add_all([inbox, camp])
    await session.flush()

    session.add(Sequence(campaign_id=camp.id, position=0, subject="S", body="B"))
    leads = [Lead(owner_id=user.id, email=f"l{i}@example.com") for i in range(4)]
    session.add_all(leads)
    await session.flush()

    cls = [
        CampaignLead(campaign_id=camp.id, lead_id=leads[0].id, enrollment_status="active"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[1].id, enrollment_status="bounced"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[2].id, enrollment_status="unsubscribed"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[3].id, enrollment_status="needs_custom_email"),
    ]
    session.add_all(cls)
    await session.flush()

    session.add_all([
        EmailLog(lead_id=leads[0].id, campaign_id=camp.id, inbox_id=inbox.id, sequence_index=0, opened=True, clicked=True),
        EmailLog(lead_id=leads[1].id, campaign_id=camp.id, inbox_id=inbox.id, sequence_index=0, opened=True, clicked=False),
        EmailLog(lead_id=leads[2].id, campaign_id=camp.id, inbox_id=inbox.id, sequence_index=0, opened=False, clicked=False),
    ])
    await session.flush()

    stats = await _campaign_stats_for(session, [camp.id])
    row = stats[camp.id]
    assert row["emails_sent"] == 3
    assert row["open_rate"] == pytest.approx(2 / 3)
    assert row["click_rate"] == pytest.approx(1 / 3)
    assert row["bounced"] == 1
    assert row["unsubscribed"] == 1
    assert row["needs_custom_email"] == 1
    assert row["sequences"] == 1
