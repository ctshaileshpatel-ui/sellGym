"""Centralized 10-point Pre-Send Safety Gate.

Evaluated immediately before EVERY outbound campaign message (initial AND
follow-up). Never cancels an entire campaign because of one invalid prospect
and never automatically activates a campaign.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.campaign_approval import is_campaign_authorized_to_send
from app.email_health.config import (
    catch_all_policy,
    is_email_health_enabled,
    is_pre_send_enforcement_enabled,
    unknown_policy,
)
from app.email_health.events import record_delivery_event
from app.email_health.validator import (
    BLOCKED_STATUSES,
    CATCH_ALL,
    DISPOSABLE,
    HARD_BOUNCED,
    INVALID,
    SUPPRESSED,
    TEMPORARY_CHECK_FAILURE,
    UNKNOWN,
    UNSUBSCRIBED,
    normalize_email_and_domain,
    validate_single_email,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailLog,
    EmailValidationRecord,
    Inbox,
    Lead,
)
from app.time import utcnow


@dataclass(frozen=True)
class PreSendGateDecision:
    allow: bool
    action: str  # "allow" | "block" | "hold"
    code: str
    reason: str
    status: str = ""
    enforced: bool = True


async def evaluate_pre_send_safety_gate(
    db: AsyncSession,
    *,
    campaign: Campaign,
    cl: CampaignLead,
    lead: Lead,
    inbox: Optional[Inbox],
    sequence_index: int = 0,
    skip_dns: bool = False,
    record_event: bool = True,
    enforce_override: Optional[bool] = None,
) -> PreSendGateDecision:
    """Run all 10 centralized pre-send checks without mutating campaign approval."""
    if not is_email_health_enabled():
        return PreSendGateDecision(True, "allow", "disabled", "Email Health system disabled", enforced=False)

    enforce = is_pre_send_enforcement_enabled() if enforce_override is None else bool(enforce_override)
    norm_email, _dom, _local, syntax_ok, syntax_err = normalize_email_and_domain(lead.email or "")

    # 1. Campaign approval status (ALWAYS mandatory regardless of enforcement flag)
    ok_camp, camp_reason = is_campaign_authorized_to_send(campaign)
    if not ok_camp:
        return PreSendGateDecision(False, "hold", "campaign_not_authorized", camp_reason, enforced=True)

    # 2. Prospect-specific status
    if getattr(cl, "sending_paused", False):
        return PreSendGateDecision(False, "hold", "prospect_paused", "Sending is paused for this prospect", enforced=True)
    enr = (getattr(cl, "enrollment_status", None) or "active").lower()
    if enr in ("bounced", "unsubscribed", "wrong_person", "completed"):
        return PreSendGateDecision(
            False, "block", f"enrollment_{enr}", f"Prospect enrollment status '{enr}' blocks sending", status=enr.upper(), enforced=True
        )

    # 3. Sender inbox authorization
    if inbox is None or getattr(inbox, "is_deleted", False):
        return PreSendGateDecision(False, "hold", "inbox_missing", "Assigned sender inbox is missing or deleted", enforced=True)
    if getattr(inbox, "paused", False):
        return PreSendGateDecision(False, "hold", "inbox_paused", f"Sender inbox {inbox.email} is paused", enforced=True)

    # 4. Duplicate send prevention (exact same campaign + lead + sequence_index already sent)
    dup_sent = await db.scalar(
        select(EmailLog.id)
        .where(
            EmailLog.campaign_id == campaign.id,
            EmailLog.lead_id == lead.id,
            EmailLog.sequence_index == sequence_index,
        )
        .limit(1)
    )
    if dup_sent is not None:
        return PreSendGateDecision(
            False, "block", "duplicate_sequence_send",
            f"Sequence step {sequence_index} was already sent to {norm_email} in this campaign",
            enforced=True,
        )

    # 5. Syntax invalid
    if not syntax_ok:
        decision = PreSendGateDecision(
            False, "block", "invalid_syntax", syntax_err or "Invalid recipient email syntax", status=INVALID, enforced=True
        )
        if record_event:
            await record_delivery_event(
                db, owner_id=campaign.owner_id, campaign_id=campaign.id,
                inbox_id=inbox.id, lead_id=lead.id, recipient_email=norm_email,
                event_type="pre_send_blocked", error_code="INVALID_SYNTAX",
                reason=decision.reason, is_permanent=True, source="pre_send_gate",
                dedupe_key=f"psg:{campaign.id}:{lead.id}:{sequence_index}:invalid_syntax",
            )
        return decision

    # 6. Hard-bounce / suppression / unsubscribe (ALWAYS checked from Lead & validation table)
    lead_status = (getattr(lead, "status", None) or "").lower()
    if lead_status == "unsubscribed":
        return PreSendGateDecision(
            False, "block", "unsubscribed", "Recipient is globally unsubscribed", status=UNSUBSCRIBED, enforced=True
        )
    if lead_status == "bounced":
        return PreSendGateDecision(
            False, "block", "hard_bounced", "Recipient previously hard-bounced", status=HARD_BOUNCED, enforced=True
        )
    if lead_status == "invalid":
        return PreSendGateDecision(
            False, "block", "suppressed", "Recipient is marked invalid/suppressed", status=SUPPRESSED, enforced=True
        )

    # 7. Check cached EmailValidationRecord (TTL-aware) or validate via centralized service
    val_status = ""
    val_reason = ""
    now = utcnow()
    rec = (
        await db.execute(
            select(EmailValidationRecord).where(
                EmailValidationRecord.owner_id == campaign.owner_id,
                EmailValidationRecord.email_normalized == norm_email,
            )
        )
    ).scalar_one_or_none()

    if rec is not None and (rec.expires_at is None or rec.expires_at > now):
        val_status = rec.status
        val_reason = rec.failure_reason or ""
    elif enforce:
        res = await validate_single_email(
            norm_email,
            db=db,
            owner_id=campaign.owner_id,
            skip_dns=skip_dns,
            persist=True,
        )
        val_status = res.status
        val_reason = res.failure_reason or ""
    else:
        # Read-only audit mode: do not block unknown/unvalidated recipients on DNS
        return PreSendGateDecision(
            True, "allow", "audit_mode_pass",
            "Passed mandatory compliance checks (read-only audit mode; strict DNS enforcement flag is off)",
            enforced=False,
        )

    # 8. Confirmed blocked statuses (hard bounce, unsubscribed, suppressed, invalid, disposable)
    if val_status in BLOCKED_STATUSES:
        decision = PreSendGateDecision(
            False,
            "block",
            val_status.lower(),
            val_reason or f"Blocked by recipient validation status '{val_status}'",
            status=val_status,
            enforced=True,
        )
        if record_event:
            await record_delivery_event(
                db, owner_id=campaign.owner_id, campaign_id=campaign.id,
                inbox_id=inbox.id, lead_id=lead.id, recipient_email=norm_email,
                event_type="pre_send_blocked", error_code=val_status,
                reason=decision.reason, is_permanent=True, source="pre_send_gate",
                dedupe_key=f"psg:{campaign.id}:{lead.id}:{sequence_index}:{val_status}",
            )
        return decision

    # 9. Temporary validation failure -> controlled retry (hold, never permanent invalid!)
    if val_status == TEMPORARY_CHECK_FAILURE:
        if enforce:
            return PreSendGateDecision(
                False, "hold", "temporary_check_failure",
                val_reason or "Temporary DNS/validation failure — slot held for retry",
                status=val_status, enforced=True,
            )
        return PreSendGateDecision(True, "allow", "temp_check_audit_allow", val_reason, status=val_status, enforced=False)

    # 10. Configurable risk policies for CATCH_ALL and UNKNOWN
    if val_status == CATCH_ALL and enforce:
        pol = catch_all_policy()
        if pol == "block":
            return PreSendGateDecision(False, "block", "catch_all_blocked", "Blocked by catch-all policy", status=CATCH_ALL, enforced=True)
        if pol == "hold":
            return PreSendGateDecision(False, "hold", "catch_all_held", "Held by catch-all policy", status=CATCH_ALL, enforced=True)

    if val_status == UNKNOWN and enforce:
        pol = unknown_policy()
        if pol == "block":
            return PreSendGateDecision(False, "block", "unknown_blocked", "Blocked by unknown-recipient policy", status=UNKNOWN, enforced=True)
        if pol == "hold":
            return PreSendGateDecision(False, "hold", "unknown_held", "Held by unknown-recipient policy", status=UNKNOWN, enforced=True)

    return PreSendGateDecision(True, "allow", "ok", "Passed centralized pre-send safety gate", status=val_status, enforced=enforce)
