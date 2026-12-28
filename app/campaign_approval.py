"""Backend-enforced campaign approval and send-authorization helpers."""
from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import and_

if TYPE_CHECKING:
    from app.models import Campaign

AUTHORIZED_CAMPAIGN_STATUSES = frozenset({"active", "scheduled", "running"})


def is_campaign_authorized_to_send(campaign: "Campaign") -> tuple[bool, str]:
    """Return ``(authorized, reason)`` checking paused, status, approval, and version match."""
    if campaign is None:
        return False, "Campaign missing"
    if getattr(campaign, "paused", True):
        return False, "Campaign is paused"
    status = str(getattr(campaign, "status", "draft") or "draft").lower()
    if status not in AUTHORIZED_CAMPAIGN_STATUSES:
        return False, f"Campaign status '{status}' is not active"
    approval_status = str(getattr(campaign, "approval_status", "DRAFT") or "DRAFT").upper()
    if approval_status != "APPROVED":
        return False, f"Campaign approval_status is '{approval_status}', requires 'APPROVED'"
    approved_ver = getattr(campaign, "approved_version", None)
    config_ver = int(getattr(campaign, "config_version", 1) or 1)
    if approved_ver is None or int(approved_ver) != config_ver:
        return False, (
            f"Campaign configuration version ({config_ver}) differs from approved version ({approved_ver})"
        )
    return True, ""


def campaign_send_authorized_clause():
    """SQLAlchemy filter clause matching ``is_campaign_authorized_to_send``."""
    from app.models import Campaign

    return and_(
        Campaign.paused.is_(False),
        Campaign.status.in_(tuple(AUTHORIZED_CAMPAIGN_STATUSES)),
        Campaign.approval_status == "APPROVED",
        Campaign.approved_version.isnot(None),
        Campaign.approved_version == Campaign.config_version,
    )


def invalidate_campaign_approval(campaign: "Campaign") -> bool:
    """Bump ``config_version`` and revoke approval when critical settings change.

    Returns True when a previously active/approved campaign was transitioned
    to ``PENDING_APPROVAL`` + paused so it cannot send until re-confirmed.
    """
    current_ver = int(getattr(campaign, "config_version", 1) or 1)
    campaign.config_version = current_ver + 1

    was_approved = str(getattr(campaign, "approval_status", "DRAFT") or "DRAFT").upper() == "APPROVED"
    was_active = (
        not bool(getattr(campaign, "paused", True))
        or str(getattr(campaign, "status", "draft") or "draft").lower() in AUTHORIZED_CAMPAIGN_STATUSES
    )
    if was_approved or was_active:
        campaign.approval_status = "PENDING_APPROVAL"
        campaign.approved_version = None
        campaign.paused = True
        campaign.status = "pending_approval"
        return True
    return False
