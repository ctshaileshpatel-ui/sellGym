"""Comprehensive test suite for Email Health Intelligence & Campaign Protection.

Uses mocked DNS/transports — zero real emails sent and zero external network calls.
"""
from __future__ import annotations

import datetime as dt
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.email_health.auditor import run_campaign_email_health_audit
from app.email_health.domain_diagnostics import check_sender_domain_diagnostics
from app.email_health.events import classify_send_failure, record_delivery_event
from app.email_health.inbox_health import build_campaign_inbox_matrix, build_inboxes_health
from app.email_health.pre_send_gate import evaluate_pre_send_safety_gate
from app.email_health.scoring import (
    build_recommendations,
    compute_recipient_list_health_score,
)
from app.email_health.validator import (
    CATCH_ALL,
    DISPOSABLE,
    ELIGIBILITY_BLOCKED,
    ELIGIBILITY_ELIGIBLE,
    ELIGIBILITY_RISKY,
    ELIGIBILITY_UNKNOWN,
    HARD_BOUNCED,
    INVALID,
    MX_VALID,
    ROLE_BASED,
    SUPPRESSED,
    TEMPORARY_CHECK_FAILURE,
    UNSUBSCRIBED,
    DomainCheckResult,
    normalize_email_and_domain,
    validate_emails_batch,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailHealthAuditJob,
    EmailLog,
    EmailOpen,
    GmailAccount,
    Inbox,
    Lead,
    LeadReply,
    User,
)
from app.reply_classification import classify_reply_deterministic
from app.routers.email_health import router as email_health_router
from app.tracking_events import classify_open_user_agent, record_email_open
from app.time import utcnow


async def _make_user(db: AsyncSession, email: str, username: str) -> User:
    u = User(email=email, username=username, role="user", is_active=True)
    db.add(u)
    await db.flush()
    return u


async def _make_campaign(
    db: AsyncSession,
    owner: User,
    name: str,
    *,
    approved: bool = True,
    paused: bool = False,
    status: str = "active",
) -> Campaign:
    c = Campaign(
        owner_id=owner.id,
        name=name,
        paused=paused,
        status=status,
        approval_status="APPROVED" if approved else "DRAFT",
        approved_version=1 if approved else None,
        config_version=1,
    )
    db.add(c)
    await db.flush()
    return c


def _make_test_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(email_health_router)

    async def _override_db():
        yield db

    async def _override_user():
        return user

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    return app


# ── 1. Normalization & Validation ────────────────────────────────────────────

def test_normalize_email_and_idna():
    norm, dom, local, ok, err = normalize_email_and_domain("  Alice@EXAMPLE.COM. ")
    assert ok and norm == "alice@example.com" and dom == "example.com" and local == "alice" and err == ""

    norm_idna, dom_idna, _l, ok_idna, _e = normalize_email_and_domain("info@münchen.de")
    assert ok_idna
    assert dom_idna == "xn--mnchen-3ya.de"
    assert norm_idna.endswith("@xn--mnchen-3ya.de")

    for bad in ("", "no-at-sign", "a..b@domain.com", ".a@domain.com", "a@b.invalid", "a\x00@b.com"):
        _, _, _, ok_bad, _ = normalize_email_and_domain(bad)
        assert not ok_bad, f"Expected invalid for {bad!r}"


@pytest.mark.asyncio
async def test_validator_covers_statuses_and_honesty_rules(session: AsyncSession):
    db_session = session
    u = await _make_user(db_session, "owner@test.co", "owner1")
    db_session.add_all([
        Lead(owner_id=u.id, email="bounced@acme.com", status="bounced"),
        Lead(owner_id=u.id, email="unsub@acme.com", status="unsubscribed"),
        Lead(owner_id=u.id, email="suppressed@acme.com", status="invalid"),
        Lead(owner_id=u.id, email="catchall@acme.com", status="active", email_verification_status="catch_all"),
    ])
    await db_session.commit()

    async def fake_dns(domain, *, db=None, cache=None, skip_dns=False):
        mapping = {
            "acme.com": DomainCheckResult(domain="acme.com", domain_exists=True, mx_valid=True, mx_records=["mx.acme.com"], source="dns_mock"),
            "nullmx.org": DomainCheckResult(domain="nullmx.org", domain_exists=True, mx_valid=False, has_null_mx=True, error="Null MX", source="dns_mock"),
            "missing.org": DomainCheckResult(domain="missing.org", domain_exists=False, mx_valid=False, error="NXDOMAIN", source="dns_mock"),
            "tempfail.org": DomainCheckResult(domain="tempfail.org", domain_exists=None, mx_valid=None, is_temporary_error=True, error="Timeout", source="dns_mock"),
        }
        return mapping.get(domain, DomainCheckResult(domain=domain, domain_exists=True, mx_valid=True, mx_records=["mx.ok.com"], source="dns_mock"))

    with patch("app.email_health.validator.check_recipient_domain_dns", side_effect=fake_dns):
        results = await validate_emails_batch(
            [
                "valid@acme.com",
                "bad-syntax",
                "bounced@acme.com",
                "unsub@acme.com",
                "suppressed@acme.com",
                "catchall@acme.com",
                "info@acme.com",
                "throwaway@mailinator.com",
                "user@nullmx.org",
                "nobody@missing.org",
                "later@tempfail.org",
                "valid@acme.com",  # duplicate
            ],
            db=db_session,
            owner_id=u.id,
            persist=True,
        )

    by_idx = results
    assert by_idx[0].status == MX_VALID and by_idx[0].send_eligibility == ELIGIBILITY_ELIGIBLE
    assert "not confirmed" in by_idx[0].failure_reason.lower()
    assert by_idx[1].status == INVALID and by_idx[1].send_eligibility == ELIGIBILITY_BLOCKED
    assert by_idx[2].status == HARD_BOUNCED and by_idx[2].send_eligibility == ELIGIBILITY_BLOCKED
    assert by_idx[3].status == UNSUBSCRIBED and by_idx[3].send_eligibility == ELIGIBILITY_BLOCKED
    assert by_idx[4].status == SUPPRESSED and by_idx[4].send_eligibility == ELIGIBILITY_BLOCKED
    # Catch-all must NEVER be classified as confirmed invalid
    assert by_idx[5].status == CATCH_ALL and by_idx[5].send_eligibility == ELIGIBILITY_RISKY
    assert by_idx[6].status == ROLE_BASED and by_idx[6].send_eligibility == ELIGIBILITY_RISKY
    assert by_idx[7].status == DISPOSABLE and by_idx[7].send_eligibility == ELIGIBILITY_BLOCKED
    assert by_idx[8].status == INVALID and by_idx[8].has_null_mx is True
    assert by_idx[9].status == INVALID and by_idx[9].domain_exists is False
    # Temporary DNS failure must NOT become permanent INVALID
    assert by_idx[10].status == TEMPORARY_CHECK_FAILURE and by_idx[10].send_eligibility == ELIGIBILITY_UNKNOWN
    assert by_idx[11].is_duplicate is True


# ── 2. Existing Campaign Audit (500 prospects, read-only) ────────────────────

@pytest.mark.asyncio
async def test_campaign_audit_500_prospects_preserves_history(session: AsyncSession):
    db_session = session
    u = await _make_user(db_session, "audit@test.co", "auditor")
    camp = await _make_campaign(db_session, u, "Audit 500 Campaign", approved=False, paused=True, status="draft")
    inb = Inbox(owner_id=u.id, email="sender@test.co", provider="gmail")
    db_session.add(inb)
    await db_session.flush()

    leads = []
    for i in range(500):
        st = "bounced" if i < 10 else ("unsubscribed" if i < 20 else "active")
        em = f"info@company{i % 25}.com" if i in range(20, 30) else f"p{i}@company{i % 25}.com"
        leads.append(Lead(owner_id=u.id, email=em, name=f"Lead {i}", status=st))
    db_session.add_all(leads)
    await db_session.flush()

    cls = [CampaignLead(campaign_id=camp.id, lead_id=l.id) for l in leads]
    db_session.add_all(cls)
    await db_session.flush()

    # Create historical EmailLog that MUST remain untouched
    db_session.add(EmailLog(lead_id=leads[0].id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, subject="Historical"))
    job = EmailHealthAuditJob(owner_id=u.id, campaign_id=camp.id, status="queued", total_prospects=500)
    db_session.add(job)
    await db_session.commit()

    finished = await run_campaign_email_health_audit(db_session, job.id, batch_size=120, skip_dns=True)
    assert finished.status == "completed"
    assert finished.processed_prospects == 500
    assert finished.hard_bounced_count == 10
    assert finished.unsubscribed_count == 10
    assert finished.already_contacted_count == 1

    # Campaign remains draft/paused (never auto-activated) & EmailLog intact
    await db_session.refresh(camp)
    assert camp.paused is True and camp.approval_status == "DRAFT"
    logs = (await db_session.execute(select(EmailLog).where(EmailLog.campaign_id == camp.id))).scalars().all()
    assert len(logs) == 1


# ── 3. Centralized Pre-Send Safety Gate (Initial + Follow-up) ────────────────

@pytest.mark.asyncio
async def test_pre_send_safety_gate_rules(session: AsyncSession):
    db_session = session
    u = await _make_user(db_session, "gate@test.co", "gateuser")
    inb = Inbox(owner_id=u.id, email="s@test.co", provider="gmail", paused=False)
    db_session.add(inb)
    await db_session.flush()

    camp_draft = await _make_campaign(db_session, u, "Draft", approved=False, paused=True, status="draft")
    camp_live = await _make_campaign(db_session, u, "Live", approved=True, paused=False, status="active")

    good = Lead(owner_id=u.id, email="alice@valid.com", status="active")
    bounced = Lead(owner_id=u.id, email="bounced@valid.com", status="bounced")
    unsub = Lead(owner_id=u.id, email="unsub@valid.com", status="unsubscribed")
    bad_syn = Lead(owner_id=u.id, email="not-an-email", status="active")
    db_session.add_all([good, bounced, unsub, bad_syn])
    await db_session.flush()

    cl_draft = CampaignLead(campaign_id=camp_draft.id, lead_id=good.id)
    cl_good = CampaignLead(campaign_id=camp_live.id, lead_id=good.id)
    cl_bounced = CampaignLead(campaign_id=camp_live.id, lead_id=bounced.id)
    cl_unsub = CampaignLead(campaign_id=camp_live.id, lead_id=unsub.id)
    cl_bad = CampaignLead(campaign_id=camp_live.id, lead_id=bad_syn.id)
    db_session.add_all([cl_draft, cl_good, cl_bounced, cl_unsub, cl_bad])
    await db_session.commit()

    # Unapproved campaign must be held
    d1 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_draft, cl=cl_draft, lead=good, inbox=inb, skip_dns=True, enforce_override=True)
    assert not d1.allow and d1.code == "campaign_not_authorized"

    # Hard bounce, unsub, invalid syntax must be blocked
    d2 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_bounced, lead=bounced, inbox=inb, skip_dns=True, enforce_override=True)
    assert not d2.allow and d2.action == "block"
    d3 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_unsub, lead=unsub, inbox=inb, skip_dns=True, enforce_override=True)
    assert not d3.allow and d3.action == "block"
    d4 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_bad, lead=bad_syn, inbox=inb, skip_dns=True, enforce_override=True)
    assert not d4.allow and d4.action == "block"

    # Valid prospect allowed for initial send
    d5 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_good, lead=good, inbox=inb, sequence_index=0, skip_dns=True, enforce_override=True)
    assert d5.allow

    # Duplicate sequence_index=0 prevented, but follow-up sequence_index=1 allowed
    db_session.add(EmailLog(lead_id=good.id, campaign_id=camp_live.id, inbox_id=inb.id, sequence_index=0))
    await db_session.commit()
    d6 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_good, lead=good, inbox=inb, sequence_index=0, skip_dns=True, enforce_override=True)
    assert not d6.allow and d6.code == "duplicate_sequence_send"
    d7 = await evaluate_pre_send_safety_gate(db_session, campaign=camp_live, cl=cl_good, lead=good, inbox=inb, sequence_index=1, skip_dns=True, enforce_override=True)
    assert d7.allow


# ── 4. Sender Inbox Health, Campaign Matrix & Domain Diagnostics ─────────────

@pytest.mark.asyncio
async def test_sender_inbox_health_and_matrix(session: AsyncSession):
    db_session = session
    u = await _make_user(db_session, "inb@test.co", "inbuser")
    camp = await _make_campaign(db_session, u, "Sender Test", approved=True, paused=False)
    inb_ok = Inbox(owner_id=u.id, email="healthy@brand.com", provider="gmail")
    inb_disc = Inbox(owner_id=u.id, email="expired@brand.com", provider="gmail")
    db_session.add_all([inb_ok, inb_disc])
    await db_session.flush()

    db_session.add(GmailAccount(inbox_id=inb_ok.id, google_email="healthy@brand.com", access_token="tok", refresh_token="ref"))
    db_session.add(GmailAccount(inbox_id=inb_disc.id, google_email="expired@brand.com", access_token="", refresh_token=""))
    lead = Lead(owner_id=u.id, email="prospect@corp.com")
    db_session.add(lead)
    await db_session.flush()

    db_session.add(EmailLog(lead_id=lead.id, campaign_id=camp.id, inbox_id=inb_ok.id, sequence_index=0))
    await record_delivery_event(db_session, owner_id=u.id, event_type="rate_limited", inbox_id=inb_ok.id, campaign_id=camp.id, reason="429 rate limit")
    await record_delivery_event(db_session, owner_id=u.id, event_type="auth_failure", inbox_id=inb_disc.id, campaign_id=camp.id, reason="invalid_grant")
    await db_session.commit()

    inboxes = await build_inboxes_health(db_session, u.id, days=30, skip_dns=True)
    by_email = {i["email"]: i for i in inboxes}
    assert by_email["expired@brand.com"]["status"] == "DISCONNECTED"
    assert by_email["expired@brand.com"]["connection"]["requires_reconnect"] is True
    assert by_email["healthy@brand.com"]["sending"]["api_accepted_sends"] == 1
    assert by_email["healthy@brand.com"]["sending"]["rate_limit_errors"] == 1

    matrix = await build_campaign_inbox_matrix(db_session, u.id, days=30)
    assert len(matrix) == 1 and matrix[0]["inbox_email"] == "healthy@brand.com"

    recs = build_recommendations(recipient_counts={"hard_bounced": 2}, inboxes=inboxes)
    assert any("Authorization expired" in r["problem"] for r in recs)


def test_failure_and_reply_and_open_classification():
    ev_t, is_perm, _ = classify_send_failure("bounce", "550 5.1.1 user unknown")
    assert ev_t == "hard_bounce" and is_perm is True
    ev_t2, is_perm2, _ = classify_send_failure("temporary", "429 quota exceeded")
    assert ev_t2 == "quota_exceeded" and is_perm2 is False

    # OOO & bounce excluded from HUMAN_REPLY
    assert classify_reply_deterministic(from_email="mailer-daemon@google.com", subject="Delivery Status Notification (Failure)", text_body="550 5.1.1 user unknown").classification == "BOUNCE"
    assert classify_reply_deterministic(from_email="alice@acme.com", subject="Automatic reply: Out of office", text_body="On vacation until Monday").classification == "OUT_OF_OFFICE"
    assert classify_reply_deterministic(from_email="alice@acme.com", subject="Re: Proposal", text_body="Thanks, let's chat Thursday at 2pm.").classification == "HUMAN_REPLY"

    now = utcnow()
    cls_proxy, _ = classify_open_user_agent(user_agent="Mozilla/5.0 GoogleImageProxy", opened_at=now, sent_at=now - dt.timedelta(minutes=5))
    assert cls_proxy == "AUTOMATED_OR_PROXY"
    cls_fast, _ = classify_open_user_agent(user_agent="Mozilla/5.0 Safari", opened_at=now, sent_at=now - dt.timedelta(seconds=1))
    assert cls_fast == "AUTOMATED_OR_PROXY"


# ── 5. API Flow: CSV Preview/Report + Tenant Isolation ───────────────────────

@pytest.mark.asyncio
async def test_api_csv_preview_report_and_tenant_isolation(session: AsyncSession):
    db_session = session
    u1 = await _make_user(db_session, "u1@test.co", "u1")
    u2 = await _make_user(db_session, "u2@test.co", "u2")
    camp_u1 = await _make_campaign(db_session, u1, "U1 Camp")
    db_session.add(Lead(owner_id=u1.id, email="bad@acme.com", status="bounced"))
    await db_session.commit()

    app1 = _make_test_app(db_session, u1)
    csv_bytes = b"email,name\ngood@acme.com,Alice\nbad@acme.com,Bob\ngood@acme.com,Dup\n=EVIL@bad,Inj\n"

    async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as client:
        r_prev = await client.post(
            "/api/email-health/csv/preview?skip_dns=true",
            files={"file": ("leads.csv", csv_bytes, "text/csv")},
        )
        assert r_prev.status_code == 200
        counts = r_prev.json()["counts"]
        assert counts["total_uploaded"] == 4
        assert counts["previously_bounced"] == 1
        assert counts["duplicate"] == 1
        assert counts["invalid"] == 1

        r_rep = await client.post(
            "/api/email-health/csv/report?skip_dns=true",
            files={"file": ("leads.csv", csv_bytes, "text/csv")},
        )
        assert r_rep.status_code == 200
        assert "sellgym-email-health-report.csv" in r_rep.headers.get("content-disposition", "")
        assert "'=evil@bad" in r_rep.text.lower()

        r_ov = await client.get("/api/email-health/overview?skip_dns=true")
        assert r_ov.status_code == 200
        assert len(r_ov.json()["charts"]) == 8

    # Tenant isolation: u2 must NOT see u1's campaign or validation records
    app2 = _make_test_app(db_session, u2)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client:
        r_c = await client.get(f"/api/email-health/campaigns/{camp_u1.id}")
        assert r_c.status_code in (403, 404)
        r_rec = await client.get("/api/email-health/recipients")
        assert r_rec.status_code == 200 and r_rec.json()["total"] == 0
