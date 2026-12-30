"""Tests for sender-limit inbox pausing, global bounce suppression & default pre-send enforcement."""
from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from app.database import Base, AsyncSessionLocal, engine
from app.email_health.config import is_pre_send_enforcement_enabled
from app.email_health.events import pause_inbox_for_sender_limit, suppress_bounced_lead_globally
from app.email_health.pre_send_gate import evaluate_pre_send_safety_gate
from app.models import (
    Campaign,
    CampaignLead,
    EmailDeliveryEvent,
    EmailValidationRecord,
    Inbox,
    Lead,
    QueueSlot,
    User,
)
from app.reply_classification import is_sender_limit_bounce


def test_is_sender_limit_bounce_detection():
    assert is_sender_limit_bounce(
        subject="Quick question for Level Nine",
        text_body="You have reached a limit for sending mail. Your message was not sent.",
    ) is True
    assert is_sender_limit_bounce(
        subject="Delivery Status Notification (Failure)",
        text_body="550 5.4.5 Daily user sending limit exceeded.",
    ) is True
    assert is_sender_limit_bounce(
        subject="Error 403",
        text_body="userRateLimitExceeded: quotaExceeded",
    ) is True
    assert is_sender_limit_bounce(
        subject="Address not found",
        text_body="Your message wasn't delivered to ghost@example.org because the address couldn't be found. 550 5.1.1",
    ) is False
    assert is_sender_limit_bounce(
        subject="Delivery Status Notification (Failure)",
        text_body="550 User unknown",
    ) is False


def test_pre_send_enforcement_defaults_true(monkeypatch):
    monkeypatch.delenv("EMAIL_HEALTH_PRE_SEND_ENFORCE", raising=False)
    assert is_pre_send_enforcement_enabled() is True
    monkeypatch.setenv("EMAIL_HEALTH_PRE_SEND_ENFORCE", "false")
    assert is_pre_send_enforcement_enabled() is False


@pytest.mark.asyncio
async def test_sender_limit_pauses_inbox_without_bouncing_lead():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        u = User(email="owner-lim@test.io", username="ownerlim", role="user", is_active=True)
        db.add(u)
        await db.flush()

        inb = Inbox(owner_id=u.id, email="hisellgym@gmail.com", provider="gmail", paused=False)
        camp = Campaign(owner_id=u.id, name="Test Limit Camp", status="active", approval_status="APPROVED")
        lead = Lead(owner_id=u.id, email="innocent@realcompany.io", name="Innocent", status="active")
        db.add_all([inb, camp, lead])
        await db.flush()

        cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
        db.add(cl)
        await db.flush()
        slot = QueueSlot(
            campaign_lead_id=cl.id,
            inbox_id=inb.id,
            sequence_index=0,
            scheduled_date=dt.datetime.utcnow(),
            position_in_day=1,
            status="scheduled",
        )
        db.add(slot)
        await db.commit()

        paused_now = await pause_inbox_for_sender_limit(
            db,
            inbox=inb,
            owner_id=u.id,
            campaign_id=camp.id,
            lead_id=lead.id,
            recipient_email=lead.email,
            reason="You have reached a limit for sending mail.",
            source="gmail_ndr",
        )
        await db.commit()

        assert paused_now is True
        await db.refresh(inb)
        await db.refresh(lead)
        await db.refresh(cl)
        assert inb.paused is True
        # Innocent recipient MUST remain active with slot intact
        assert lead.status == "active"
        assert cl.enrollment_status == "active"
        rem_slots = (await db.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id))).scalars().all()
        assert len(rem_slots) == 1
        ev = (
            await db.execute(
                select(EmailDeliveryEvent).where(
                    EmailDeliveryEvent.inbox_id == inb.id,
                    EmailDeliveryEvent.error_code == "SENDER_LIMIT_EXCEEDED",
                )
            )
        ).scalar_one_or_none()
        assert ev is not None
        assert ev.is_permanent is False


@pytest.mark.asyncio
async def test_global_hard_bounce_blocks_all_campaigns_and_followups():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        u = User(email="owner-bnc@test.io", username="ownerbnc", role="user", is_active=True)
        db.add(u)
        await db.flush()

        inb = Inbox(owner_id=u.id, email="sender@company.io", provider="gmail", paused=False)
        c1 = Campaign(owner_id=u.id, name="Camp 1", status="active", approval_status="APPROVED")
        c2 = Campaign(
            owner_id=u.id,
            name="Camp 2",
            status="active",
            paused=False,
            approval_status="APPROVED",
            approved_at=dt.datetime.utcnow(),
            approved_by_user_id=u.id,
            approved_version=1,
            config_version=1,
        )
        dead_lead = Lead(owner_id=u.id, email="doesnotexist@company.io", name="Ghost", status="active")
        db.add_all([inb, c1, c2, dead_lead])
        await db.flush()

        cl1 = CampaignLead(campaign_id=c1.id, lead_id=dead_lead.id, enrollment_status="contacted")
        cl2 = CampaignLead(campaign_id=c2.id, lead_id=dead_lead.id, enrollment_status="active")
        db.add_all([cl1, cl2])
        await db.flush()

        db.add_all([
            QueueSlot(campaign_lead_id=cl1.id, inbox_id=inb.id, sequence_index=1, scheduled_date=dt.datetime.utcnow(), position_in_day=1, status="scheduled"),
            QueueSlot(campaign_lead_id=cl2.id, inbox_id=inb.id, sequence_index=0, scheduled_date=dt.datetime.utcnow(), position_in_day=2, status="scheduled"),
        ])
        await db.commit()

        affected = await suppress_bounced_lead_globally(
            db,
            lead=dead_lead,
            reason="550 5.1.1 Address not found",
            owner_id=u.id,
            evidence_source="inbound_dsn_bounce",
        )
        await db.commit()

        assert len(affected) == 2
        await db.refresh(dead_lead)
        await db.refresh(cl1)
        await db.refresh(cl2)
        assert dead_lead.status == "bounced"
        assert cl1.enrollment_status == "bounced"
        assert cl2.enrollment_status == "bounced"
        # ZERO queued slots remain across BOTH campaigns
        rem_slots = (
            await db.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id.in_([cl1.id, cl2.id])))
        ).scalars().all()
        assert rem_slots == []

        val_rec = (
            await db.execute(
                select(EmailValidationRecord).where(
                    EmailValidationRecord.owner_id == u.id,
                    EmailValidationRecord.email_normalized == "doesnotexist@company.io",
                )
            )
        ).scalar_one_or_none()
        assert val_rec is not None
        assert val_rec.status == "HARD_BOUNCED"
        assert val_rec.send_eligibility == "blocked"

        # Pre-send gate blocks even on a fresh future enrollment in c2
        dec = await evaluate_pre_send_safety_gate(
            db,
            campaign=c2,
            cl=cl2,
            lead=dead_lead,
            inbox=inb,
            sequence_index=0,
            skip_dns=True,
            record_event=False,
        )
        assert dec.allow is False
        assert dec.action == "block"
