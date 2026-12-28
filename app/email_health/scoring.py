"""Deterministic, explainable health scoring & smart recommendations engine."""
from __future__ import annotations

from typing import Any

from app.time import utcnow


def compute_recipient_list_health_score(counts: dict[str, int]) -> dict[str, Any]:
    """Score recipient list health 0..100 based strictly on observed validation counts."""
    total = int(counts.get("total", 0))
    if total <= 0:
        return {
            "score": None,
            "label": "Insufficient data",
            "status": "UNKNOWN",
            "factors": ["No validated recipient addresses available yet."],
            "note": "Reflects list hygiene evidence only, not sender reputation or guaranteed deliverability.",
        }

    eligible = int(counts.get("eligible", 0))
    risky = int(counts.get("risky", 0))
    blocked = int(counts.get("blocked", 0))
    unknown = int(counts.get("unknown", 0))
    hard_bounced = int(counts.get("hard_bounced", 0))
    suppressed = int(counts.get("suppressed", 0))

    blocked_pct = blocked / total
    risky_pct = risky / total
    unknown_pct = unknown / total

    score = 100.0
    score -= min(65.0, blocked_pct * 90.0)
    score -= min(25.0, risky_pct * 40.0)
    score -= min(15.0, unknown_pct * 20.0)
    score_int = max(0, min(100, int(round(score))))

    factors = [
        f"{eligible} of {total} ({round(eligible / total * 100, 1)}%) eligible",
    ]
    if blocked:
        factors.append(f"{blocked} blocked ({round(blocked_pct * 100, 1)}%) including {hard_bounced} hard-bounced and {suppressed} suppressed")
    if risky:
        factors.append(f"{risky} risky ({round(risky_pct * 100, 1)}%) — catch-all, role-based, or soft-bounced")
    if unknown:
        factors.append(f"{unknown} unknown ({round(unknown_pct * 100, 1)}%) — pending or inconclusive validation")

    if score_int >= 80:
        status, label = "HEALTHY", "Healthy"
    elif score_int >= 55:
        status, label = "WARNING", "Needs attention"
    else:
        status, label = "CRITICAL", "Critical"

    return {
        "score": score_int,
        "label": label,
        "status": status,
        "factors": factors,
        "note": "Deterministic score from validation & bounce evidence only; not a guarantee of inbox placement.",
    }


def compute_inbox_health_score(inboxes: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate sender inbox health score from connected inbox evidence."""
    if not inboxes:
        return {
            "score": None,
            "label": "No connected inboxes",
            "status": "UNKNOWN",
            "factors": ["Connect a Gmail, Office 365, or SMTP inbox to track sending health."],
            "note": "Based on connection state, sending errors, and domain authentication — not third-party reputation scores.",
        }

    scored = [i["health_score"] for i in inboxes if i.get("health_score") is not None]
    healthy = sum(1 for i in inboxes if i.get("status") == "HEALTHY")
    warning = sum(1 for i in inboxes if i.get("status") == "WARNING")
    critical = sum(1 for i in inboxes if i.get("status") in ("CRITICAL", "DISCONNECTED"))

    if not scored:
        return {
            "score": None,
            "label": "Insufficient data",
            "status": "UNKNOWN",
            "factors": [f"{len(inboxes)} inbox(es) connected with insufficient diagnostics."],
            "note": "Based on connection state, sending errors, and domain authentication.",
        }

    avg = int(round(sum(scored) / len(scored)))
    if critical > 0 and avg < 60:
        status, label = "CRITICAL", "Critical"
    elif warning > 0 or critical > 0 or avg < 80:
        status, label = "WARNING", "Needs attention"
    else:
        status, label = "HEALTHY", "Healthy"

    factors = [
        f"{healthy} healthy, {warning} needing attention, {critical} critical/disconnected out of {len(inboxes)} inbox(es)",
    ]
    return {
        "score": avg,
        "label": label,
        "status": status,
        "factors": factors,
        "note": "Reflects OAuth/connection status, observed send errors, and SPF/DKIM/DMARC DNS checks — not Google reputation.",
    }


def compute_campaign_health_score(
    *,
    recipient_score: dict[str, Any],
    inbox_health_status: str | None = None,
    bounce_rate_pct: float = 0.0,
    total_sent: int = 0,
) -> dict[str, Any]:
    """Combine recipient hygiene and observed campaign delivery metrics."""
    base = recipient_score.get("score")
    if base is None and total_sent == 0:
        return {
            "score": None,
            "label": "Insufficient data",
            "status": "UNKNOWN",
            "factors": ["Audit campaign prospects or send emails to compute campaign health."],
            "note": "Deterministic score from available evidence only.",
        }

    score = float(base if base is not None else 85)
    factors = list(recipient_score.get("factors") or [])

    if total_sent > 0:
        if bounce_rate_pct >= 5.0:
            score -= 25.0
            factors.append(f"High observed bounce rate: {bounce_rate_pct:.1f}% across {total_sent} sent email(s)")
        elif bounce_rate_pct >= 2.0:
            score -= 12.0
            factors.append(f"Elevated observed bounce rate: {bounce_rate_pct:.1f}% across {total_sent} sent email(s)")
        else:
            factors.append(f"Low observed bounce rate: {bounce_rate_pct:.1f}% across {total_sent} sent email(s)")

    if inbox_health_status in ("CRITICAL", "DISCONNECTED"):
        score -= 20.0
        factors.append("One or more assigned sender inboxes are critical or disconnected")
    elif inbox_health_status == "WARNING":
        score -= 8.0
        factors.append("One or more assigned sender inboxes need attention")

    final = max(0, min(100, int(round(score))))
    if final >= 80:
        status, label = "HEALTHY", "Healthy"
    elif final >= 55:
        status, label = "WARNING", "Needs attention"
    else:
        status, label = "CRITICAL", "Critical"

    return {
        "score": final,
        "label": label,
        "status": status,
        "factors": factors,
        "note": "Based strictly on observed recipient validation, bounce history, and inbox diagnostics.",
    }


def build_recommendations(
    *,
    recipient_counts: dict[str, int],
    inboxes: list[dict[str, Any]],
    campaigns: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Generate deterministic, evidence-backed recommendations."""
    now_iso = utcnow().isoformat() + "Z"
    recs: list[dict[str, Any]] = []

    if recipient_counts.get("hard_bounced", 0) > 0:
        n = int(recipient_counts["hard_bounced"])
        recs.append({
            "id": "rec-hard-bounced",
            "severity": "CRITICAL",
            "problem": f"{n} recipient address(es) previously generated confirmed hard bounces.",
            "evidence": f"{n} hard-bounced record(s) found in bounce history / suppression ledger.",
            "recommended_action": "Keep these recipients blocked and remove them from active CSV lists before re-uploading.",
            "target_type": "recipients",
            "target_id": None,
            "detected_at": now_iso,
        })

    if recipient_counts.get("invalid", 0) > 0:
        n = int(recipient_counts["invalid"])
        recs.append({
            "id": "rec-invalid-domains",
            "severity": "CRITICAL",
            "problem": f"{n} recipient address(es) have invalid syntax or non-usable mail exchange configuration.",
            "evidence": f"{n} record(s) flagged INVALID by syntax/DNS/Null-MX checks.",
            "recommended_action": "Correct typos or exclude these addresses before sending.",
            "target_type": "recipients",
            "target_id": None,
            "detected_at": now_iso,
        })

    if recipient_counts.get("suppressed", 0) > 0:
        n = int(recipient_counts["suppressed"])
        recs.append({
            "id": "rec-suppressed",
            "severity": "WARNING",
            "problem": f"Your lists contain {n} previously suppressed recipient(s).",
            "evidence": f"{n} record(s) matched bounce, complaint, or invalid suppression rules.",
            "recommended_action": "Confirm pre-send protection stays active so suppressed contacts cannot receive follow-ups.",
            "target_type": "recipients",
            "target_id": None,
            "detected_at": now_iso,
        })

    if recipient_counts.get("catch_all", 0) > 0:
        n = int(recipient_counts["catch_all"])
        recs.append({
            "id": "rec-catch-all",
            "severity": "INFO",
            "problem": f"{n} address(es) belong to catch-all domains.",
            "evidence": "Catch-all domains accept all mail during server handshakes; mailbox existence is unknown.",
            "recommended_action": "Review your catch-all send policy (allow with warning, hold, or block) and monitor bounces closely.",
            "target_type": "recipients",
            "target_id": None,
            "detected_at": now_iso,
        })

    if recipient_counts.get("temporary_failure", 0) > 0:
        n = int(recipient_counts["temporary_failure"])
        recs.append({
            "id": "rec-temp-dns",
            "severity": "INFO",
            "problem": f"{n} recipient(s) encountered temporary validation/DNS failures.",
            "evidence": "DNS timeouts/SERVFAIL are never treated as permanent invalid.",
            "recommended_action": "Re-run validation later to resolve inconclusive domains.",
            "target_type": "recipients",
            "target_id": None,
            "detected_at": now_iso,
        })

    for inb in inboxes:
        inb_id = inb.get("id")
        inb_email = inb.get("email")
        status = inb.get("status")
        conn = inb.get("connection") or {}
        sending = inb.get("sending") or {}
        dom = inb.get("domain_diagnostics") or {}

        if status == "DISCONNECTED" or conn.get("requires_reconnect"):
            recs.append({
                "id": f"rec-inbox-auth-{inb_id}",
                "severity": "CRITICAL",
                "problem": f"Authorization expired or disconnected for inbox {inb_email}.",
                "evidence": conn.get("status_reason") or "OAuth token expired, missing, or revoked.",
                "recommended_action": f"Reconnect {inb_email} from Inboxes to resume safe sending.",
                "target_type": "inbox",
                "target_id": inb_id,
                "detected_at": now_iso,
            })

        rate_errs = int(sending.get("rate_limit_errors", 0)) + int(sending.get("quota_errors", 0))
        if rate_errs >= 2:
            recs.append({
                "id": f"rec-inbox-rate-{inb_id}",
                "severity": "WARNING",
                "problem": f"Inbox {inb_email} experienced repeated API rate-limit or quota errors ({rate_errs}).",
                "evidence": f"{sending.get('rate_limit_errors', 0)} rate-limit and {sending.get('quota_errors', 0)} quota error event(s).",
                "recommended_action": "Lower daily send limits or increase wait interval between emails for this inbox.",
                "target_type": "inbox",
                "target_id": inb_id,
                "detected_at": now_iso,
            })

        if int(sending.get("permanent_failures", 0)) >= 3:
            recs.append({
                "id": f"rec-inbox-perm-{inb_id}",
                "severity": "CRITICAL",
                "problem": f"Inbox {inb_email} recorded {sending['permanent_failures']} permanent failures/bounces.",
                "evidence": f"Permanent failure count reached warning level on {inb_email}.",
                "recommended_action": "Audit prospect lists assigned to this inbox before increasing send volume.",
                "target_type": "inbox",
                "target_id": inb_id,
                "detected_at": now_iso,
            })

        if dom.get("dmarc_status") == "MISSING":
            recs.append({
                "id": f"rec-domain-dmarc-{inb_id}",
                "severity": "WARNING",
                "problem": f"Sender domain '{dom.get('domain')}' has no detectable DMARC record.",
                "evidence": f"DNS TXT lookup at _dmarc.{dom.get('domain')} returned no v=DMARC1 record.",
                "recommended_action": "Publish a DMARC TXT record (starting with p=none) and verify SPF/DKIM alignment.",
                "target_type": "inbox",
                "target_id": inb_id,
                "detected_at": now_iso,
            })

        if dom.get("spf_status") == "MISSING":
            recs.append({
                "id": f"rec-domain-spf-{inb_id}",
                "severity": "WARNING",
                "problem": f"Sender domain '{dom.get('domain')}' has no detectable SPF record.",
                "evidence": f"DNS TXT lookup on {dom.get('domain')} returned no v=spf1 record.",
                "recommended_action": "Publish an SPF TXT record authorizing your email provider.",
                "target_type": "inbox",
                "target_id": inb_id,
                "detected_at": now_iso,
            })

    for camp in campaigns or []:
        if camp.get("bounce_rate_pct", 0) >= 5.0 and camp.get("sent", 0) >= 5:
            recs.append({
                "id": f"rec-camp-bounce-{camp['campaign_id']}",
                "severity": "CRITICAL",
                "problem": f"Campaign '{camp['campaign_name']}' has an elevated bounce rate ({camp['bounce_rate_pct']:.1f}%).",
                "evidence": f"{camp.get('hard_bounced', 0)} bounce(s) across {camp.get('sent', 0)} sent message(s).",
                "recommended_action": "Run an Email Health Audit on this campaign and review flagged addresses before resuming.",
                "target_type": "campaign",
                "target_id": camp["campaign_id"],
                "detected_at": now_iso,
            })

    sev_rank = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    recs.sort(key=lambda r: sev_rank.get(r["severity"], 9))
    return recs
