"""Deterministic-first reply classification + analytics aggregation helpers.

Canonical classifications:
- HUMAN_REPLY
- OUT_OF_OFFICE
- AUTOMATED_REPLY
- DELIVERY_FAILURE
- BOUNCE
- MAIL_BLOCKED
- UNSUBSCRIBE
- UNKNOWN
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any, Optional

CANONICAL_REPLY_CLASSES = (
    "HUMAN_REPLY",
    "OUT_OF_OFFICE",
    "AUTOMATED_REPLY",
    "DELIVERY_FAILURE",
    "BOUNCE",
    "MAIL_BLOCKED",
    "UNSUBSCRIBE",
    "UNKNOWN",
)

PRIMARY_HUMAN_REPLY_CLASSES = ("HUMAN_REPLY",)

_MAILER_DAEMON_RE = re.compile(
    r"^(?:mailer-daemon|postmaster|mail-?delivery|noreply-dmarc|bounce[^@]*)@",
    re.IGNORECASE,
)

_NOREPLY_SENDER_RE = re.compile(
    r"^(?:no-?reply|do-?not-?reply|auto-?reply|automated|notifications?|system)@",
    re.IGNORECASE,
)

_MAIL_BLOCKED_RE = re.compile(
    r"(?:550[\s-]5\.7\.|554[\s-]5\.7\.|policy\s+rejection|rejected\s+by\s+|"
    r"blocked\s+(?:by|for|using)|spamhaus|barracuda|proofpoint|mimecast|"
    r"blacklisted|dnsbl|dmarc\s+fail|spf\s+fail|dkim\s+fail|sender\s+verify|"
    r"security\s+policy|banned\s+sender|message\s+blocked)",
    re.IGNORECASE,
)

_PERMANENT_BOUNCE_RE = re.compile(
    r"(?:550[\s-]5\.1\.1|550[\s-]5\.2\.1|552[\s-]5\.2\.2|"
    r"user\s+unknown|mailbox\s+unavailable|no\s+such\s+user|"
    r"address\s+(?:not\s+found|couldn't\s+be\s+found)|does\s+not\s+exist|"
    r"recipient\s+address\s+rejected|unknown\s+user|account\s+disabled|"
    r"mailbox\s+full|over\s+quota|invalid\s+recipient)",
    re.IGNORECASE,
)

_DELIVERY_FAILURE_RE = re.compile(
    r"(?:delivery\s+status\s+notification|undeliverable|mail\s+delivery\s+failed|"
    r"delivery\s+has\s+failed(?:\s+to\s+these\s+recipients)?|delivery\s+incomplete|delivery\s+delayed|"
    r"your\s+message\s+wasn't\s+delivered|technical\s+details\s+of\s+permanent\s+failure|"
    r"diagnostic-code:|final-recipient:|action:\s*failed|"
    r"returned\s+mail|message\s+not\s+delivered|could\s+not\s+be\s+delivered|"
    r"\b4(?:21|50|51|52)\b|\b4\.\d+\.\d+\b|\b5\.\d+\.\d+\b)",
    re.IGNORECASE,
)

_OOO_RE = re.compile(
    r"(?:out\s+of\s+(?:the\s+)?office|\booo\b|on\s+(?:annual\s+|parental\s+|medical\s+)?(?:leave|vacation|holiday|pto)|"
    r"away\s+from\s+(?:the\s+)?(?:office|my\s+desk)|returning\s+(?:on|to\s+(?:the\s+)?office)|"
    r"limited\s+access\s+to\s+email|automatic\s+reply|auto-?reply:\s*out)",
    re.IGNORECASE,
)

_AUTO_REPLY_RE = re.compile(
    r"(?:this\s+is\s+an?\s+auto(?:matic|mated)\s+(?:reply|response|acknowledg(?:e)?ment)|"
    r"we\s+(?:have\s+)?received\s+your\s+(?:email|message|request)|"
    r"thank\s+you\s+for\s+contacting|ticket\s*(?:#|number|id)|"
    r"do\s+not\s+reply\s+to\s+this\s+(?:automated|system)\s+email)",
    re.IGNORECASE,
)

_UNSUB_RE = re.compile(
    r"(?:\bunsubscribe\b|remove\s+me\s+from|take\s+me\s+off|opt[\s-]?out|"
    r"stop\s+(?:emailing|messaging|contacting)\s+me|do\s+not\s+(?:email|contact)\s+me)",
    re.IGNORECASE,
)

# Sender-side sending quota / Gmail daily limit notices MUST NEVER mark an
# innocent recipient as hard-bounced; they must pause the SENDER inbox instead.
_SENDER_LIMIT_RE = re.compile(
    r"(?:you\s+have\s+reached\s+a\s+limit\s+for\s+sending\s+mail|"
    r"daily\s+user\s+sending\s+(?:limit|quota)\s+exceeded|"
    r"daily\s+sending\s+(?:limit|quota)\s+exceeded|"
    r"exceeded\s+(?:your|the)\s+(?:daily\s+)?(?:mail|email|message|sending)\s+(?:limit|quota)|"
    r"sending\s+quota\s+exceeded|"
    r"message\s+sending\s+rate\s+exceeded|"
    r"too\s+many\s+messages\s+sent|"
    r"user[\s-]?rate\s+limit\s+exceeded|"
    r"quotaexceeded|"
    r"\b5\.4\.5\b)",
    re.IGNORECASE,
)


def is_sender_limit_bounce(
    *,
    subject: str = "",
    text_body: str = "",
    html_body: str = "",
) -> bool:
    """Return True if a bounce/NDR indicates the SENDER hit a provider sending limit."""
    plain = text_body or ""
    if not plain and html_body:
        plain = re.sub(r"<[^>]+>", " ", html_body)
    combined = f"{subject or ''}\n{plain[:4000]}"
    return bool(_SENDER_LIMIT_RE.search(combined))


@dataclass(frozen=True)
class ReplyClassificationResult:
    classification: str  # One of CANONICAL_REPLY_CLASSES
    source: str          # "rule" | "ai" | "default"
    reason: str
    is_permanent_bounce: bool = False


def normalize_headers_dict(raw_headers: Any) -> dict[str, str]:
    """Normalize dict or JSON-encoded list/dict headers into lowercase key -> str."""
    if not raw_headers:
        return {}
    data = raw_headers
    if isinstance(raw_headers, str):
        try:
            data = json.loads(raw_headers)
        except Exception:
            return {}
    out: dict[str, str] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if k:
                out[str(k).strip().lower()] = str(v or "").strip()
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("name"):
                out[str(item["name"]).strip().lower()] = str(item.get("value") or "").strip()
    return out


def classify_reply_deterministic(
    *,
    from_email: str = "",
    subject: str = "",
    text_body: str = "",
    html_body: str = "",
    raw_headers: Any = None,
    is_dsn: bool = False,
    is_auto_submitted: bool = False,
) -> ReplyClassificationResult:
    """Deterministically classify an inbound reply before optional AI refinement."""
    headers = normalize_headers_dict(raw_headers)
    raw_sender = (from_email or headers.get("from", "")).strip()
    sender = (parseaddr(raw_sender)[1] or raw_sender).strip().lower()
    subj = (subject or headers.get("subject", "")).strip()
    plain = (text_body or "").strip()
    if not plain and html_body:
        plain = re.sub(r"<[^>]+>", " ", html_body).strip()
    combined = f"{subj}\n{plain[:3000]}"

    auto_submitted = headers.get("auto-submitted", "").lower()
    x_autoreply = headers.get("x-autoreply", "").lower()
    x_autorespond = headers.get("x-autorespond", "").lower()
    x_auto_suppress = headers.get("x-auto-response-suppress", "").lower()
    precedence = headers.get("precedence", "").lower()
    content_type = headers.get("content-type", "").lower()
    return_path = headers.get("return-path", "").strip()
    x_failed = headers.get("x-failed-recipients", "").strip()

    has_auto_header = bool(
        is_auto_submitted
        or (auto_submitted and auto_submitted != "no")
        or x_autoreply in ("yes", "true", "1")
        or x_autorespond in ("yes", "true", "1")
        or bool(x_auto_suppress)
        or precedence in ("auto_reply", "bulk", "junk", "list")
    )

    dsn_signal = bool(
        is_dsn
        or _MAILER_DAEMON_RE.match(sender)
        or "mail delivery subsystem" in raw_sender.lower()
        or bool(x_failed)
        or return_path in ("<>", "< >")
        or "multipart/report" in content_type
        or "delivery-status" in content_type
    )

    # 1. Blocked / policy rejection
    if (dsn_signal or _DELIVERY_FAILURE_RE.search(combined)) and _MAIL_BLOCKED_RE.search(combined):
        return ReplyClassificationResult(
            classification="MAIL_BLOCKED",
            source="rule",
            reason="SMTP policy rejection or block indicator detected",
            is_permanent_bounce=True,
        )

    # 2. Hard bounce
    if dsn_signal and _PERMANENT_BOUNCE_RE.search(combined):
        return ReplyClassificationResult(
            classification="BOUNCE",
            source="rule",
            reason="Permanent SMTP recipient bounce detected",
            is_permanent_bounce=True,
        )
    if _PERMANENT_BOUNCE_RE.search(subj) or ("550" in combined and "5.1.1" in combined):
        return ReplyClassificationResult(
            classification="BOUNCE",
            source="rule",
            reason="SMTP 550 5.1.1 / permanent user unknown bounce",
            is_permanent_bounce=True,
        )

    # 3. Delivery failure / DSN notice (delayed or generic failure)
    if dsn_signal or _DELIVERY_FAILURE_RE.search(subj):
        is_perm = bool(re.search(r"\b5\d{2}\b|\b5\.\d+\.\d+\b|action:\s*failed", combined, re.I))
        return ReplyClassificationResult(
            classification="DELIVERY_FAILURE",
            source="rule",
            reason="DSN / delivery failure status notification",
            is_permanent_bounce=is_perm,
        )

    # 4. Out of Office
    if _OOO_RE.search(combined) and (has_auto_header or _OOO_RE.search(subj) or len(plain) < 1200):
        return ReplyClassificationResult(
            classification="OUT_OF_OFFICE",
            source="rule",
            reason="Out-of-office / vacation indicator detected",
        )

    # 5. Automated reply
    if has_auto_header or _NOREPLY_SENDER_RE.match(sender) or _AUTO_REPLY_RE.search(combined):
        return ReplyClassificationResult(
            classification="AUTOMATED_REPLY",
            source="rule",
            reason="Automated header or system acknowledgement pattern detected",
        )

    # 6. Explicit Unsubscribe
    if _UNSUB_RE.search(combined) and len(plain) <= 600:
        return ReplyClassificationResult(
            classification="UNSUBSCRIBE",
            source="rule",
            reason="Explicit unsubscribe / opt-out phrase detected",
        )

    # 7. Empty / unclassifiable payload
    if not subj and not plain:
        return ReplyClassificationResult(
            classification="UNKNOWN",
            source="rule",
            reason="Empty reply subject and body",
        )

    # 8. Substantive non-automated reply -> HUMAN_REPLY
    return ReplyClassificationResult(
        classification="HUMAN_REPLY",
        source="rule",
        reason="Inbound message without DSN or automated headers",
    )


def map_ai_label_to_canonical(ai_label: Optional[str]) -> tuple[str, str]:
    """Map legacy AI classifier output to canonical classification."""
    lbl = (ai_label or "").strip().lower()
    if lbl == "out_of_office":
        return "OUT_OF_OFFICE", "AI classifier identified out-of-office autoresponder"
    if lbl == "auto_reply":
        return "AUTOMATED_REPLY", "AI classifier identified automated reply"
    if lbl == "unsubscribed":
        return "UNSUBSCRIBE", "AI classifier identified unsubscribe request"
    if lbl in ("interested", "not_interested", "wrong_person"):
        return "HUMAN_REPLY", f"AI classifier identified human reply ({lbl})"
    return "HUMAN_REPLY", "Human reply"


def canonical_to_legacy_det_class(res: ReplyClassificationResult) -> Optional[str]:
    """Map canonical classification back to legacy `det_class` tokens for existing callers."""
    if res.classification in ("BOUNCE", "MAIL_BLOCKED"):
        return "bounce"
    if res.classification == "DELIVERY_FAILURE":
        return "bounce" if res.is_permanent_bounce else None
    if res.classification == "OUT_OF_OFFICE":
        return "out_of_office"
    if res.classification == "AUTOMATED_REPLY":
        return "auto_reply"
    if res.classification == "UNSUBSCRIBE":
        return "unsubscribed"
    return None


def should_stop_campaign_sequence(classification: str, stop_on_reply: bool = True) -> bool:
    """Return True only when follow-ups for this prospect should stop."""
    c = (classification or "").upper()
    if c in ("UNSUBSCRIBE", "BOUNCE", "MAIL_BLOCKED"):
        return True
    if c == "HUMAN_REPLY":
        return bool(stop_on_reply)
    # OUT_OF_OFFICE, AUTOMATED_REPLY, DELIVERY_FAILURE, UNKNOWN do NOT cancel sequence on their own
    return False


async def backfill_historical_lead_reply_classifications(conn) -> dict[str, int]:
    """Reclassify legacy LeadReply rows created before deterministic classification existed.

    Safe to run idempotently on both PostgreSQL and SQLite:
    1. Aligns rows whose CampaignLead is already marked bounced/unsubscribed/OOO/auto_reply.
    2. Inspects mirrored Gmail/SMTP/Office365/Inbound messages linked via EmailLog thread_id
       so historical DSN bounces (e.g. mailer-daemon / Delivery Status Notification) are
       reclassified out of HUMAN_REPLY metrics.
    """
    from sqlalchemy import text

    stats = {"from_enrollment": 0, "from_messages": 0}

    sql_steps = [
        (
            "BOUNCE",
            "historical_bounced_campaign_lead",
            "cl.enrollment_status = 'bounced'",
        ),
        (
            "UNSUBSCRIBE",
            "historical_unsubscribed_campaign_lead",
            "cl.enrollment_status = 'unsubscribed'",
        ),
        (
            "OUT_OF_OFFICE",
            "historical_ooo_interest_status",
            "cl.interest_status = 'out_of_office'",
        ),
        (
            "AUTOMATED_REPLY",
            "historical_auto_reply_interest_status",
            "cl.interest_status = 'auto_reply'",
        ),
    ]
    for cls_val, reason_val, cond_sql in sql_steps:
        res = await conn.execute(
            text(
                f"""
                UPDATE lead_reply
                SET classification = :cls,
                    classification_source = 'backfill',
                    classification_reason = :reason
                WHERE (classification IS NULL OR classification = 'HUMAN_REPLY')
                  AND EXISTS (
                      SELECT 1 FROM campaign_lead cl
                      WHERE cl.lead_id = lead_reply.lead_id
                        AND cl.campaign_id = lead_reply.campaign_id
                        AND {cond_sql}
                  )
                """
            ),
            {"cls": cls_val, "reason": reason_val},
        )
        stats["from_enrollment"] += int(getattr(res, "rowcount", 0) or 0)

    # Message-level inspection for remaining legacy HUMAN_REPLY/NULL lead_reply rows
    candidate_rows = (
        await conn.execute(
            text(
                """
                SELECT lr.id, lr.lead_id, lr.campaign_id, l.email
                FROM lead_reply lr
                JOIN lead l ON l.id = lr.lead_id
                WHERE lr.classification IS NULL OR lr.classification = 'HUMAN_REPLY'
                """
            )
        )
    ).fetchall()

    for lr_id, lead_id, camp_id, lead_email in candidate_rows:
        thread_rows = (
            await conn.execute(
                text(
                    """
                    SELECT DISTINCT inbox_id, thread_id
                    FROM email_log
                    WHERE lead_id = :lid AND campaign_id = :cid AND inbox_id IS NOT NULL AND thread_id IS NOT NULL
                    """
                ),
                {"lid": lead_id, "cid": camp_id},
            )
        ).fetchall()

        classifications_seen: list[ReplyClassificationResult] = []
        lead_email_norm = (lead_email or "").strip().lower()

        for inb_id, th_id in thread_rows:
            gm_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT headers_json, snippet, body_plain, body_html
                        FROM gmail_message
                        WHERE inbox_id = :iid AND thread_id = :tid
                        """
                    ),
                    {"iid": inb_id, "tid": th_id},
                )
            ).fetchall()
            for hdr_json, snippet, b_plain, b_html in gm_rows:
                hdrs = normalize_headers_dict(hdr_json)
                from_addr = (parseaddr(hdrs.get("from", ""))[1] or hdrs.get("from", "")).strip().lower()
                # Skip outbound messages from our own inbox unless headers look like DSN
                if not from_addr and not hdrs.get("subject"):
                    continue
                res_cls = classify_reply_deterministic(
                    from_email=hdrs.get("from", ""),
                    subject=hdrs.get("subject", ""),
                    text_body=(b_plain or snippet or ""),
                    html_body=(b_html or ""),
                    raw_headers=hdr_json,
                )
                if res_cls.classification != "HUMAN_REPLY" or (lead_email_norm and lead_email_norm in from_addr):
                    classifications_seen.append(res_cls)

            smtp_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT from_address, subject, body_plain, body_html
                        FROM smtp_message
                        WHERE inbox_id = :iid AND thread_key = :tid AND direction = 'received'
                        """
                    ),
                    {"iid": inb_id, "tid": th_id},
                )
            ).fetchall()
            for from_addr, subj, b_plain, b_html in smtp_rows:
                res_cls = classify_reply_deterministic(
                    from_email=from_addr or "",
                    subject=subj or "",
                    text_body=b_plain or "",
                    html_body=b_html or "",
                )
                classifications_seen.append(res_cls)

            o365_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT from_address, subject, body_plain, body_html
                        FROM office365_message
                        WHERE inbox_id = :iid AND conversation_id = :tid
                        """
                    ),
                    {"iid": inb_id, "tid": th_id},
                )
            ).fetchall()
            for from_addr, subj, b_plain, b_html in o365_rows:
                res_cls = classify_reply_deterministic(
                    from_email=from_addr or "",
                    subject=subj or "",
                    text_body=b_plain or "",
                    html_body=b_html or "",
                )
                if res_cls.classification != "HUMAN_REPLY" or (
                    lead_email_norm and lead_email_norm in (from_addr or "").strip().lower()
                ):
                    classifications_seen.append(res_cls)

        # Also inspect inbound_webhook_event linked to this (lead_id, campaign_id) via reply_routing_token
        inb_ev_rows = (
            await conn.execute(
                text(
                    """
                    SELECT iwe.from_email, iwe.subject, iwe.classification
                    FROM inbound_webhook_event iwe
                    JOIN reply_routing_token rrt ON rrt.id = iwe.reply_token_id
                    WHERE rrt.lead_id = :lid AND rrt.campaign_id = :cid
                    """
                ),
                {"lid": lead_id, "cid": camp_id},
            )
        ).fetchall()
        for from_addr, subj, ev_cls in inb_ev_rows:
            if ev_cls and ev_cls.upper() in CANONICAL_REPLY_CLASSES:
                classifications_seen.append(
                    ReplyClassificationResult(
                        classification=ev_cls.upper(),
                        source="backfill",
                        reason=f"inbound_webhook_event={ev_cls.upper()}",
                        is_permanent_bounce=ev_cls.upper() in ("BOUNCE", "MAIL_BLOCKED"),
                    )
                )
            else:
                classifications_seen.append(
                    classify_reply_deterministic(from_email=from_addr or "", subject=subj or "")
                )

        if not classifications_seen:
            continue
        has_human = any(c.classification == "HUMAN_REPLY" for c in classifications_seen)
        if has_human:
            continue

        # Pick strongest non-human classification (prefer BOUNCE / MAIL_BLOCKED / DELIVERY_FAILURE)
        priority = {
            "BOUNCE": 1,
            "MAIL_BLOCKED": 2,
            "DELIVERY_FAILURE": 3,
            "UNSUBSCRIBE": 4,
            "OUT_OF_OFFICE": 5,
            "AUTOMATED_REPLY": 6,
            "UNKNOWN": 7,
        }
        chosen = sorted(classifications_seen, key=lambda c: priority.get(c.classification, 99))[0]
        await conn.execute(
            text(
                """
                UPDATE lead_reply
                SET classification = :cls,
                    classification_source = 'backfill',
                    classification_reason = :reason
                WHERE id = :lr_id
                """
            ),
            {"cls": chosen.classification, "reason": chosen.reason[:250], "lr_id": lr_id},
        )
        stats["from_messages"] += 1

        if chosen.classification in ("BOUNCE", "MAIL_BLOCKED") or (
            chosen.classification == "DELIVERY_FAILURE" and chosen.is_permanent_bounce
        ):
            await conn.execute(
                text(
                    """
                    UPDATE campaign_lead
                    SET enrollment_status = 'bounced'
                    WHERE lead_id = :lid AND campaign_id = :cid AND enrollment_status IN ('active', 'completed', 'replied')
                    """
                ),
                {"lid": lead_id, "cid": camp_id},
            )
        elif chosen.classification == "OUT_OF_OFFICE":
            await conn.execute(
                text(
                    """
                    UPDATE campaign_lead
                    SET interest_status = COALESCE(interest_status, 'out_of_office')
                    WHERE lead_id = :lid AND campaign_id = :cid
                    """
                ),
                {"lid": lead_id, "cid": camp_id},
            )

    return stats
