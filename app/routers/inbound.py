"""Public inbound reply webhook router + Admin dual-delivery inspection/retry API.

Receives prospect replies routed to ``r+<token>@reply.sellgym.in`` from
Cloudflare Email Workers (or any compatible ``InboundEmailAdapter``) and
executes durable dual delivery to:
1. SellGym Unibox (atomic sequence-stopping, Unibox mirroring, notifications).
2. The client's verified Gmail inbox (original email relay preserving MIME,
   Subject, Reply-To, attachments, and threading headers).
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import delete, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_admin
from app.database import get_db
from app.durable_jobs import (
    INBOUND_GMAIL_FORWARD_JOB_KIND,
    enqueue_job,
    kick_durable_worker,
)
from app.inbound_forwarder import (
    deliver_inbound_gmail_forward,
    deserialize_outbox_payload,
    get_forward_provider_status,
    serialize_outbox_payload,
)
from app.inbound_providers import (
    InboundAuthError,
    InboundPayloadError,
    InboundPayloadTooLargeError,
    NormalizedInboundEmail,
    classify_deterministic_reply,
    compute_canonical_inbound_dedupe_key,
    get_inbound_adapter,
    get_inbound_webhook_secret,
    get_max_inbound_bytes,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailLog,
    GmailMessage,
    InboundForwardOutbox,
    InboundWebhookEvent,
    Inbox,
    Lead,
    LeadReply,
    QueueSlot,
    ReplyRoutingToken,
)
from app.rate_limit import limiter
from app.reply_routing import extract_reply_tokens_from_addresses, resolve_reply_routing_token
from app.time import utcnow

log = logging.getLogger("quickly.inbound_router")

router = APIRouter(tags=["inbound-email"])
admin_router = APIRouter(prefix="/api/admin/inbound-deliveries", tags=["admin-inbound-deliveries"])


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Read request payload incrementally, aborting cleanly above *max_bytes*."""
    cl_raw = request.headers.get("content-length")
    if cl_raw:
        try:
            if int(cl_raw) > max_bytes:
                raise HTTPException(status_code=413, detail="Inbound payload too large")
        except ValueError:
            pass

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail="Inbound payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


async def _lock_campaign_lead(db: AsyncSession, cl_id: int) -> CampaignLead | None:
    """Load CampaignLead with row-level lock on PostgreSQL (portable on SQLite)."""
    stmt = select(CampaignLead).where(CampaignLead.id == cl_id)
    try:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
    except Exception:
        pass
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def _resolve_thread_id(
    db: AsyncSession,
    *,
    token_row: ReplyRoutingToken,
    inbox: Inbox,
    inbound: NormalizedInboundEmail,
) -> str:
    if token_row.thread_id:
        return str(token_row.thread_id)
    if token_row.email_log_id:
        el = await db.get(EmailLog, token_row.email_log_id)
        if el and el.thread_id:
            return str(el.thread_id)
    if inbound.in_reply_to or inbound.references:
        candidates = [c for c in ([inbound.in_reply_to] + list(inbound.references or [])) if c]
        if candidates:
            el_rows = await db.execute(
                select(EmailLog.thread_id)
                .where(
                    EmailLog.inbox_id == inbox.id,
                    EmailLog.message_id.in_(candidates),
                    EmailLog.thread_id.isnot(None),
                )
                .limit(1)
            )
            found = el_rows.scalar_one_or_none()
            if found:
                return str(found)
    return f"inbound-{token_row.id}"


async def _resolve_outbound_message_id(
    db: AsyncSession,
    token_row: ReplyRoutingToken,
) -> str:
    if token_row.outbound_message_id:
        return str(token_row.outbound_message_id)
    if token_row.email_log_id:
        el = await db.get(EmailLog, token_row.email_log_id)
        if el and el.message_id:
            return str(el.message_id)
    return ""


async def _process_unibox_inbound(
    db: AsyncSession,
    *,
    event_row: InboundWebhookEvent,
    token_row: ReplyRoutingToken,
    inbox: Inbox,
    inbound: NormalizedInboundEmail,
    det_class: str | None,
) -> dict[str, Any]:
    """Store inbound message in Unibox, mark lead replied, stop follow-ups, prepare events."""
    lead: Lead | None = None
    if token_row.lead_id is not None:
        lead_res = await db.execute(select(Lead).where(Lead.id == token_row.lead_id))
        lead = lead_res.scalar_one_or_none()
        if (
            lead is not None
            and inbox.owner_id is not None
            and lead.owner_id is not None
            and int(lead.owner_id) != int(inbox.owner_id)
        ):
            log.warning(
                "Inbound cross-tenant lead mismatch ignored inbox_id=%s lead_id=%s",
                inbox.id,
                lead.id,
            )
            lead = None

    if lead is None and inbound.from_email:
        lead_stmt = select(Lead).where(Lead.email.ilike(inbound.from_email))
        if inbox.owner_id is not None:
            lead_stmt = lead_stmt.where(Lead.owner_id == inbox.owner_id)
        else:
            lead_stmt = lead_stmt.where(Lead.owner_id.is_(None))
        lead = (await db.execute(lead_stmt.limit(1))).scalar_one_or_none()

    thread_id = await _resolve_thread_id(db, token_row=token_row, inbox=inbox, inbound=inbound)
    now = utcnow()
    now_ms = int(now.timestamp() * 1000)

    max_ts_res = await db.execute(
        select(GmailMessage.internal_date)
        .where(GmailMessage.inbox_id == inbox.id, GmailMessage.thread_id == thread_id)
        .order_by(GmailMessage.internal_date.desc())
        .limit(1)
    )
    last_ts = max_ts_res.scalar_one_or_none()
    if last_ts is not None and now_ms <= int(last_ts):
        now_ms = int(last_ts) + 1

    snippet = (inbound.text_body or inbound.subject or "")[:200]
    from app.unibox import (
        _find_gmail_message_by_rfc_id,
        _upsert_thread,
    )

    thread_obj = await _upsert_thread(
        db,
        inbox_id=inbox.id,
        thread_id=thread_id,
        snippet=snippet,
        last_internal_date=now_ms,
    )
    if lead is not None:
        thread_obj.is_lead_thread = True
        thread_obj.unread_lead_reply = True

    from_display = (
        f"{inbound.from_name} <{inbound.from_email}>"
        if inbound.from_name and inbound.from_email
        else (inbound.from_email or "")
    )
    headers_list = [
        {"name": "From", "value": from_display},
        {"name": "To", "value": ", ".join(inbound.recipient_candidates[:3]) or inbox.email},
        {"name": "Subject", "value": inbound.subject or "(no subject)"},
        {"name": "Message-Id", "value": inbound.rfc_message_id or f"<inb-{event_row.id}@reply.sellgym.in>"},
        {"name": "Date", "value": inbound.date_header or now.strftime("%a, %d %b %Y %H:%M:%S +0000")},
    ]
    if inbound.in_reply_to:
        headers_list.append({"name": "In-Reply-To", "value": inbound.in_reply_to})

    from app.reply_classification import (
        classify_reply_deterministic,
        should_stop_campaign_sequence,
    )

    cls_res = classify_reply_deterministic(
        from_email=inbound.from_email or "",
        subject=inbound.subject or "",
        text_body=inbound.text_body or "",
        html_body=inbound.html_body or "",
        raw_headers=inbound.raw_headers,
        is_dsn=bool(getattr(inbound, "is_dsn_bounce", False)),
        is_auto_submitted=bool(getattr(inbound, "is_auto_submitted", False)),
    )
    canonical_cls = cls_res.classification

    inb_msg_id = f"inb-{event_row.id}"
    existing_synced_msg = await _find_gmail_message_by_rfc_id(
        db,
        inbox_id=inbox.id,
        thread_id=thread_id,
        rfc_message_id=inbound.rfc_message_id,
    )
    if existing_synced_msg is not None:
        inb_msg_id = existing_synced_msg.message_id
        if not existing_synced_msg.body_fetched:
            existing_synced_msg.body_fetched = True
            existing_synced_msg.body_plain = inbound.text_body or existing_synced_msg.body_plain
            existing_synced_msg.body_html = inbound.html_body or existing_synced_msg.body_html
        if not getattr(existing_synced_msg, "reply_classification", None):
            existing_synced_msg.reply_classification = canonical_cls
        if existing_synced_msg.inbound_event_id is None:
            existing_synced_msg.inbound_event_id = event_row.id
    else:
        gm_msg = GmailMessage(
            inbox_id=inbox.id,
            message_id=inb_msg_id,
            thread_id=thread_id,
            internal_date=now_ms,
            snippet=snippet,
            headers_json=json.dumps(headers_list),
            label_ids_json=json.dumps(["INBOX", "UNREAD"]),
            body_fetched=True,
            body_plain=inbound.text_body,
            body_html=inbound.html_body,
            source="inbound_reply",
            inbound_event_id=event_row.id,
            reply_classification=canonical_cls,
        )
        db.add(gm_msg)

    campaign_ids: list[int] = []
    webhook_events_to_fire: list[tuple[str, dict[str, Any]]] = []
    lead_reply_payload: dict[str, Any] | None = None

    if lead is not None:
        if token_row.campaign_id is not None:
            campaign_ids = [int(token_row.campaign_id)]
        else:
            cl_rows = await db.execute(
                select(CampaignLead.campaign_id).where(CampaignLead.lead_id == lead.id)
            )
            campaign_ids = [int(r[0]) for r in cl_rows.all()]

        locked_cls: list[CampaignLead] = []
        if campaign_ids:
            cl_id_rows = await db.execute(
                select(CampaignLead.id).where(
                    CampaignLead.lead_id == lead.id,
                    CampaignLead.campaign_id.in_(campaign_ids),
                )
            )
            for (cl_id,) in cl_id_rows.all():
                locked = await _lock_campaign_lead(db, int(cl_id))
                if locked is not None:
                    locked_cls.append(locked)

        if det_class == "bounce":
            from app.email_health.events import pause_inbox_for_sender_limit, suppress_bounced_lead_globally
            from app.reply_classification import is_sender_limit_bounce

            if is_sender_limit_bounce(
                subject=inbound.subject or "",
                text_body=inbound.text_body or "",
                html_body=inbound.html_body or "",
            ):
                log.warning(
                    "Inbound bounce is a SENDER sending-limit notice for inbox_id=%s (%s); pausing inbox and sparing lead_id=%s",
                    inbox.id, inbox.email, lead.id,
                )
                await pause_inbox_for_sender_limit(
                    db,
                    inbox=inbox,
                    owner_id=inbox.owner_id,
                    campaign_id=campaign_ids[0] if campaign_ids else None,
                    lead_id=lead.id,
                    recipient_email=lead.email,
                    reason=(snippet[:300] or inbound.subject or "Sender hit sending limit"),
                    source="inbound_dsn",
                )
            else:
                reason_txt = snippet[:300] or inbound.subject or "Inbound DSN bounce notification"
                for cl in locked_cls:
                    prev_status = cl.enrollment_status or "active"
                    cl.enrollment_status = "bounced"
                    webhook_events_to_fire.append((
                        "email.bounced",
                        {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "campaign_id": cl.campaign_id,
                            "inbox_id": inbox.id,
                            "error_type": "bounce",
                            "error_message": reason_txt,
                            "timestamp": now.isoformat() + "Z",
                        },
                    ))
                    webhook_events_to_fire.append((
                        "lead.status_changed",
                        {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "campaign_id": cl.campaign_id,
                            "old_enrollment_status": prev_status,
                            "new_enrollment_status": "bounced",
                            "reason": "Inbound DSN bounce notification",
                            "timestamp": now.isoformat() + "Z",
                        },
                    ))
                await suppress_bounced_lead_globally(
                    db,
                    lead=lead,
                    reason=reason_txt,
                    owner_id=lead.owner_id,
                    evidence_source="inbound_dsn_bounce",
                )
        else:
            new_lead_reply_recorded = False
            for cl in locked_cls:
                camp = await db.get(Campaign, cl.campaign_id)
                existing_rep = await db.execute(
                    select(LeadReply).where(
                        LeadReply.lead_id == lead.id,
                        LeadReply.campaign_id == cl.campaign_id,
                    )
                )
                rep_obj = existing_rep.scalar_one_or_none()
                if rep_obj is None:
                    db.add(
                        LeadReply(
                            lead_id=lead.id,
                            campaign_id=cl.campaign_id,
                            replied_at=now,
                            classification=canonical_cls,
                            classification_source=cls_res.source,
                            classification_reason=cls_res.reason[:255],
                        )
                    )
                    new_lead_reply_recorded = True
                elif canonical_cls == "HUMAN_REPLY" and rep_obj.classification in (
                    "OUT_OF_OFFICE",
                    "AUTOMATED_REPLY",
                    "UNKNOWN",
                ):
                    rep_obj.classification = "HUMAN_REPLY"
                    rep_obj.classification_source = cls_res.source
                    rep_obj.classification_reason = cls_res.reason[:255]

                if det_class == "unsubscribed" or canonical_cls == "UNSUBSCRIBE":
                    cl.enrollment_status = "unsubscribed"
                    cl.interest_status = None
                    lead.status = "unsubscribed"
                    webhook_events_to_fire.append((
                        "lead.unsubscribed",
                        {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "campaign_id": cl.campaign_id,
                            "inbox_id": inbox.id,
                            "timestamp": now.isoformat() + "Z",
                        },
                    ))
                else:
                    if cl.enrollment_status == "active" and canonical_cls == "HUMAN_REPLY":
                        cl.enrollment_status = "contacted"
                    if det_class in ("out_of_office", "auto_reply"):
                        cl.interest_status = det_class

                if should_stop_campaign_sequence(canonical_cls, camp is None or camp.stop_on_reply):
                    await db.execute(
                        delete(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id)
                    )

            if (existing_synced_msg is None or new_lead_reply_recorded) and canonical_cls == "HUMAN_REPLY":
                lead_reply_payload = {
                    "lead_email": inbound.from_email or lead.email,
                    "lead_id": lead.id,
                    "lead_name": lead.name or "",
                    "thread_id": thread_id,
                    "inbox_id": inbox.id,
                    "inbox_email": inbox.email,
                    "message_id": inb_msg_id,
                    "timestamp": now.isoformat() + "Z",
                }

    return {
        "thread_id": thread_id,
        "now": now,
        "lead": lead,
        "campaign_ids": campaign_ids,
        "webhook_events_to_fire": webhook_events_to_fire,
        "lead_reply_payload": lead_reply_payload,
    }


async def _publish_unibox_side_effects(
    db: AsyncSession,
    *,
    background_tasks: BackgroundTasks,
    event_row: InboundWebhookEvent,
    inbox: Inbox,
    inbound: NormalizedInboundEmail,
    det_class: str | None,
    unibox_outcome: dict[str, Any],
) -> None:
    from app.unibox import _classify_and_notify_bg, fire_lead_reply_webhook, unibox_events
    from app.webhooks import fire_webhook_event

    lead = unibox_outcome.get("lead")
    thread_id = str(unibox_outcome["thread_id"])
    now = unibox_outcome["now"]
    campaign_ids = list(unibox_outcome.get("campaign_ids") or [])
    webhook_events_to_fire = list(unibox_outcome.get("webhook_events_to_fire") or [])
    lead_reply_payload = unibox_outcome.get("lead_reply_payload")

    await unibox_events.publish({
        "type": "unibox.notification" if lead is not None else "unibox.thread.updated",
        "reason": "lead_reply" if (lead is not None and det_class != "bounce") else "inbound_email",
        "inbox_id": inbox.id,
        "thread_id": thread_id,
        "lead_id": lead.id if lead else None,
        "lead_email": inbound.from_email or (lead.email if lead else ""),
        "timestamp": now.isoformat() + "Z",
    })

    for ev_name, ev_data in webhook_events_to_fire:
        try:
            await fire_webhook_event(db, ev_name, ev_data)
        except Exception:
            log.exception("Failed firing %s webhook for inbound event_id=%s", ev_name, event_row.id)

    if lead_reply_payload is not None:
        try:
            await fire_lead_reply_webhook(db, lead_reply_payload)
        except Exception:
            log.exception("Failed firing lead.replied webhook for inbound event_id=%s", event_row.id)

    if lead is not None and campaign_ids and det_class is None:
        reply_text = inbound.text_body or inbound.html_body or inbound.subject or ""
        background_tasks.add_task(
            _classify_and_notify_bg,
            lead_id=lead.id,
            lead_email=inbound.from_email or lead.email,
            lead_name=lead.name or "",
            campaign_ids=campaign_ids,
            reply_text=reply_text,
            thread_id=thread_id,
        )


async def _ensure_outbox_payload(
    db: AsyncSession,
    *,
    event_row: InboundWebhookEvent,
    inbox: Inbox,
    inbound: NormalizedInboundEmail,
    outbound_message_id: str,
) -> InboundForwardOutbox:
    existing_ob = (
        await db.execute(
            select(InboundForwardOutbox).where(InboundForwardOutbox.inbound_event_id == event_row.id)
        )
    ).scalar_one_or_none()
    if existing_ob is not None:
        if not existing_ob.encrypted_payload:
            existing_ob.encrypted_payload = serialize_outbox_payload(
                inbound=inbound,
                outbound_message_id=outbound_message_id,
                original_to=", ".join(inbound.recipient_candidates[:3]),
            )
            await db.flush()
        return existing_ob

    ob = InboundForwardOutbox(
        inbound_event_id=event_row.id,
        inbox_id=inbox.id,
        owner_id=inbox.owner_id,
        encrypted_payload=serialize_outbox_payload(
            inbound=inbound,
            outbound_message_id=outbound_message_id,
            original_to=", ".join(inbound.recipient_candidates[:3]),
        ),
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db.add(ob)
    await db.flush()
    return ob


async def _enqueue_gmail_forward_if_needed(
    db: AsyncSession,
    *,
    event_row: InboundWebhookEvent,
    inbox: Inbox,
    background_tasks: BackgroundTasks,
) -> bool:
    if (inbox.provider or "").lower() != "gmail" or not bool(getattr(inbox, "dual_delivery_enabled", True)):
        event_row.gmail_forward_status = "disabled"
        return False
    if event_row.gmail_forward_status == "delivered":
        return False

    event_row.gmail_forward_status = "pending"
    await enqueue_job(
        db,
        INBOUND_GMAIL_FORWARD_JOB_KIND,
        {"inbound_event_id": event_row.id},
        dedupe_key=f"inbound_gmail_forward:{event_row.id}",
        max_attempts=5,
    )
    return True


@router.post("/api/inbound/reply")
@limiter.exempt
async def receive_inbound_reply(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Receive an inbound prospect email and durably deliver to both Unibox and Gmail."""
    max_bytes = get_max_inbound_bytes()
    raw_body = await _read_bounded_body(request, max_bytes)
    headers_dict = dict(request.headers)
    adapter = get_inbound_adapter(headers_dict.get("x-sellgym-provider"))

    # 1. Fail closed on missing or invalid HMAC signature / replay window
    secret = get_inbound_webhook_secret()
    try:
        adapter.verify_request(
            headers=headers_dict,
            raw_body=raw_body,
            secret=secret,
        )
    except InboundAuthError as exc:
        if "not configured" in str(exc).lower():
            log.error("Inbound reply webhook rejected: webhook secret not configured")
            raise HTTPException(status_code=503, detail="Inbound webhook not configured")
        log.warning("Inbound reply webhook rejected: unauthorized (%s)", exc)
        raise HTTPException(status_code=401, detail="Unauthorized")

    # 2. Parse provider payload cleanly
    try:
        inbound = adapter.parse_payload(headers=headers_dict, raw_body=raw_body)
    except InboundPayloadTooLargeError as exc:
        log.warning("Inbound reply webhook raw MIME exceeded limit: %s", exc)
        raise HTTPException(status_code=413, detail="Inbound email exceeds raw MIME size limit")
    except InboundPayloadError as exc:
        log.warning("Inbound reply webhook malformed payload: %s", exc)
        raise HTTPException(status_code=400, detail="Malformed inbound payload")

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    rfc_msg_hash = (
        hashlib.sha256(inbound.rfc_message_id.encode("utf-8")).hexdigest()
        if inbound.rfc_message_id
        else None
    )

    # 3. Resolve & validate cryptographic Reply-To routing token BEFORE creating/rejecting duplicates
    candidate_tokens = extract_reply_tokens_from_addresses(inbound.recipient_candidates)
    token_row, inbox, token_hash = await resolve_reply_routing_token(db, candidate_tokens)

    canonical_dedupe_key = (
        compute_canonical_inbound_dedupe_key(routing_token_hash=token_hash, inbound=inbound)
        if token_hash
        else None
    )

    # 4. Idempotency check across retries & partial-failure states
    existing_row = (
        await db.execute(
            select(InboundWebhookEvent).where(
                InboundWebhookEvent.provider == inbound.provider,
                InboundWebhookEvent.external_event_id == inbound.external_event_id,
            )
        )
    ).scalar_one_or_none()

    if existing_row is not None:
        if existing_row.unibox_status == "delivered":
            if existing_row.gmail_forward_status == "failed" and get_forward_provider_status().get("configured"):
                if token_row is not None and inbox is not None:
                    queued = await _enqueue_gmail_forward_if_needed(
                        db,
                        event_row=existing_row,
                        inbox=inbox,
                        background_tasks=background_tasks,
                    )
                    await db.commit()
                    if queued:
                        kick_durable_worker(background_tasks)
                    return JSONResponse({"ok": True, "status": "duplicate", "gmail_forward_retry_queued": queued}, status_code=200)
            return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)
        if token_row is None or inbox is None:
            return JSONResponse({"ok": True, "status": "ignored"}, status_code=202)
        event_row = existing_row
    else:
        # Check canonical message fingerprint / RFC Message-ID scoped to (inbox_id, routing_token_hash)
        if inbox is not None and token_hash is not None:
            dedupe_filters = []
            if canonical_dedupe_key:
                dedupe_filters.append(InboundWebhookEvent.canonical_dedupe_key == canonical_dedupe_key)
            if rfc_msg_hash:
                dedupe_filters.append(InboundWebhookEvent.rfc_message_id_hash == rfc_msg_hash)
            if dedupe_filters:
                prior_msg = (
                    await db.execute(
                        select(InboundWebhookEvent)
                        .where(
                            InboundWebhookEvent.inbox_id == inbox.id,
                            InboundWebhookEvent.routing_token_hash == token_hash,
                            or_(*dedupe_filters),
                            InboundWebhookEvent.unibox_status == "delivered",
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if prior_msg is not None:
                    # Return duplicate if already delivered/pending everywhere, or relay is unconfigured;
                    # if Gmail forward failed while relay IS configured, repair it without repeating Unibox.
                    if prior_msg.gmail_forward_status in ("delivered", "disabled", "skipped", "pending") or not get_forward_provider_status().get("configured"):
                        return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)
                    event_row = prior_msg
                else:
                    event_row = None
            else:
                event_row = None
        else:
            event_row = None

    det_class = classify_deterministic_reply(inbound)

    if event_row is None:
        event_row = InboundWebhookEvent(
            provider=inbound.provider,
            external_event_id=inbound.external_event_id,
            rfc_message_id_hash=rfc_msg_hash,
            canonical_dedupe_key=canonical_dedupe_key,
            rfc_message_id=(inbound.rfc_message_id or "")[:500] or None,
            payload_hash=payload_hash,
            routing_token_hash=token_hash,
            reply_token_id=token_row.id if token_row is not None else None,
            owner_id=inbox.owner_id if inbox is not None else None,
            inbox_id=inbox.id if inbox is not None else None,
            from_email=(inbound.from_email or "")[:320] or None,
            recipient_email=(inbox.email or "")[:320] or None if inbox is not None else None,
            subject=(inbound.subject or "")[:500] or None,
            status="received",
            classification=det_class or "reply",
            unibox_status="pending",
            gmail_forward_status="pending" if (inbox is not None and (inbox.provider or "").lower() == "gmail" and bool(getattr(inbox, "dual_delivery_enabled", True))) else "disabled",
            received_at=utcnow(),
        )
        db.add(event_row)
        try:
            await db.flush()
        except IntegrityError:
            await db.rollback()
            return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)

    if token_row is None or inbox is None:
        event_row.status = "ignored"
        event_row.unibox_status = "ignored"
        event_row.gmail_forward_status = "skipped"
        event_row.error_detail = "unknown_or_inactive_routing_token"
        event_row.processed_at = utcnow()
        await db.commit()
        return JSONResponse({"ok": True, "status": "ignored"}, status_code=202)

    outbound_msg_id = await _resolve_outbound_message_id(db, token_row)
    await _ensure_outbox_payload(
        db,
        event_row=event_row,
        inbox=inbox,
        inbound=inbound,
        outbound_message_id=outbound_msg_id,
    )

    unibox_outcome: dict[str, Any] | None = None
    unibox_needed = event_row.unibox_status != "delivered"
    if unibox_needed:
        try:
            async with db.begin_nested():
                unibox_outcome = await _process_unibox_inbound(
                    db,
                    event_row=event_row,
                    token_row=token_row,
                    inbox=inbox,
                    inbound=inbound,
                    det_class=det_class,
                )
            event_row.unibox_status = "delivered"
            event_row.unibox_error = None
            event_row.unibox_delivered_at = utcnow()
        except Exception as exc:
            log.exception("Unibox processing failed for inbound event_id=%s", event_row.id)
            event_row.status = "failed"
            event_row.unibox_status = "failed"
            event_row.unibox_error = str(exc)[:500]
            event_row.error_detail = f"unibox_failed: {str(exc)[:450]}"
            await db.commit()
            raise HTTPException(status_code=500, detail="Inbound Unibox processing failed")

    gmail_queued = await _enqueue_gmail_forward_if_needed(
        db,
        event_row=event_row,
        inbox=inbox,
        background_tasks=background_tasks,
    )

    event_row.status = "processed"
    event_row.processed_at = utcnow()
    await db.commit()

    if gmail_queued:
        kick_durable_worker(background_tasks)

    if unibox_outcome is not None:
        await _publish_unibox_side_effects(
            db,
            background_tasks=background_tasks,
            event_row=event_row,
            inbox=inbox,
            inbound=inbound,
            det_class=det_class,
            unibox_outcome=unibox_outcome,
        )

    return JSONResponse(
        {
            "ok": True,
            "status": "processed" if unibox_outcome is not None else "gmail_forward_retry_queued",
            "event_id": event_row.id,
            "classification": event_row.classification,
            "canonical_classification": (
                event_row.classification.upper()
                if event_row.classification in ("out_of_office", "auto_reply", "bounce")
                else ("UNSUBSCRIBE" if event_row.classification == "unsubscribed" else "HUMAN_REPLY")
            ),
            "thread_id": unibox_outcome["thread_id"] if unibox_outcome is not None else None,
            "unibox_status": event_row.unibox_status,
            "gmail_forward_status": event_row.gmail_forward_status,
        },
        status_code=200,
    )


class _RetryInboundRequest(BaseModel):
    target: Literal["auto", "gmail", "unibox", "both"] = "auto"


@admin_router.get("")
async def list_admin_inbound_deliveries(
    status: str = Query(default="all"),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_admin),
):
    """Inspect inbound reply dual-delivery telemetry and failed forwarding records."""
    stmt = (
        select(InboundWebhookEvent, InboundForwardOutbox.encrypted_payload)
        .outerjoin(InboundForwardOutbox, InboundForwardOutbox.inbound_event_id == InboundWebhookEvent.id)
        .order_by(desc(InboundWebhookEvent.received_at), desc(InboundWebhookEvent.id))
        .limit(limit)
    )
    if status == "failed":
        stmt = stmt.where(
            or_(
                InboundWebhookEvent.gmail_forward_status == "failed",
                InboundWebhookEvent.unibox_status == "failed",
            )
        )
    elif status == "pending":
        stmt = stmt.where(
            or_(
                InboundWebhookEvent.gmail_forward_status == "pending",
                InboundWebhookEvent.unibox_status == "pending",
            )
        )
    elif status == "delivered":
        stmt = stmt.where(
            InboundWebhookEvent.unibox_status == "delivered",
            InboundWebhookEvent.gmail_forward_status == "delivered",
        )

    rows = (await db.execute(stmt)).all()

    failed_gmail = int(
        await db.scalar(
            select(func.count(InboundWebhookEvent.id)).where(
                InboundWebhookEvent.gmail_forward_status == "failed"
            )
        ) or 0
    )
    failed_unibox = int(
        await db.scalar(
            select(func.count(InboundWebhookEvent.id)).where(
                InboundWebhookEvent.unibox_status == "failed"
            )
        ) or 0
    )
    pending_gmail = int(
        await db.scalar(
            select(func.count(InboundWebhookEvent.id)).where(
                InboundWebhookEvent.gmail_forward_status == "pending"
            )
        ) or 0
    )
    delivered_both = int(
        await db.scalar(
            select(func.count(InboundWebhookEvent.id)).where(
                InboundWebhookEvent.unibox_status == "delivered",
                InboundWebhookEvent.gmail_forward_status == "delivered",
            )
        ) or 0
    )

    items = [
        {
            "id": ev.id,
            "provider": ev.provider,
            "owner_id": ev.owner_id,
            "inbox_id": ev.inbox_id,
            "reply_token_id": ev.reply_token_id,
            "rfc_message_id": ev.rfc_message_id,
            "from_email": ev.from_email,
            "recipient_email": ev.recipient_email,
            "subject": ev.subject,
            "classification": ev.classification,
            "status": ev.status,
            "unibox_status": ev.unibox_status,
            "unibox_error": ev.unibox_error,
            "unibox_delivered_at": ev.unibox_delivered_at.isoformat() + "Z" if ev.unibox_delivered_at else None,
            "gmail_forward_status": ev.gmail_forward_status,
            "gmail_forward_provider": ev.gmail_forward_provider,
            "gmail_forward_attempts": ev.gmail_forward_attempts,
            "gmail_forward_last_error": ev.gmail_forward_last_error,
            "gmail_forwarded_at": ev.gmail_forwarded_at.isoformat() + "Z" if ev.gmail_forwarded_at else None,
            "received_at": ev.received_at.isoformat() + "Z" if ev.received_at else None,
            "has_outbox_payload": bool(enc_payload),
        }
        for ev, enc_payload in rows
    ]

    return {
        "relay": get_forward_provider_status(),
        "summary": {
            "failed_gmail": failed_gmail,
            "failed_unibox": failed_unibox,
            "pending_gmail": pending_gmail,
            "delivered_both": delivered_both,
        },
        "items": items,
    }


@admin_router.post("/{event_id}/retry")
async def retry_admin_inbound_delivery(
    event_id: int,
    background_tasks: BackgroundTasks,
    body: _RetryInboundRequest | None = None,
    db: AsyncSession = Depends(get_db),
    _admin=Depends(require_admin),
):
    """Retry only the failed destination(s) for an inbound reply event."""
    target = (body.target if body else "auto")
    ev = await db.get(InboundWebhookEvent, int(event_id))
    if ev is None:
        raise HTTPException(404, "Inbound delivery record not found")

    inbox = await db.get(Inbox, ev.inbox_id) if ev.inbox_id else None
    if inbox is None or getattr(inbox, "is_deleted", False):
        raise HTTPException(409, "Target inbox is deleted or missing")

    ob = (
        await db.execute(select(InboundForwardOutbox).where(InboundForwardOutbox.inbound_event_id == ev.id))
    ).scalar_one_or_none()

    unibox_retried = False
    unibox_post_commit = None
    if target in ("auto", "unibox", "both") and ev.unibox_status != "delivered":
        if ob is None or not ob.encrypted_payload:
            raise HTTPException(409, "Cannot retry Unibox: encrypted outbox payload missing")
        tok = await db.get(ReplyRoutingToken, ev.reply_token_id) if ev.reply_token_id else None
        if tok is None:
            raise HTTPException(409, "Cannot retry Unibox: reply routing token missing")

        outbox_data = deserialize_outbox_payload(ob.encrypted_payload)
        inbound = NormalizedInboundEmail(
            provider=ev.provider,
            external_event_id=ev.external_event_id,
            recipient_candidates=list(outbox_data.get("recipient_candidates") or []),
            from_email=str(outbox_data.get("from_email") or ""),
            from_name=str(outbox_data.get("from_name") or ""),
            subject=str(outbox_data.get("subject") or ""),
            rfc_message_id=str(outbox_data.get("rfc_message_id") or ""),
            in_reply_to=str(outbox_data.get("in_reply_to") or ""),
            references=list(outbox_data.get("references") or []),
            date_header=str(outbox_data.get("date_header") or ""),
            text_body=str(outbox_data.get("text_body") or ""),
            html_body=str(outbox_data.get("html_body") or ""),
            raw_html_body=str(outbox_data.get("html_body") or ""),
            raw_mime_b64=str(outbox_data.get("raw_mime_b64") or ""),
        )
        det_class = classify_deterministic_reply(inbound)
        async with db.begin_nested():
            outcome = await _process_unibox_inbound(
                db,
                event_row=ev,
                token_row=tok,
                inbox=inbox,
                inbound=inbound,
                det_class=det_class,
            )
        ev.unibox_status = "delivered"
        ev.unibox_error = None
        ev.unibox_delivered_at = utcnow()
        ev.status = "processed"
        ev.processed_at = utcnow()
        unibox_retried = True
        unibox_post_commit = (inbound, det_class, outcome)

    gmail_retried = False
    gmail_result = None
    if target in ("auto", "gmail", "both") and ev.gmail_forward_status != "delivered":
        gmail_result = await deliver_inbound_gmail_forward(db, ev.id)
        gmail_retried = True

    await db.commit()
    if unibox_post_commit is not None:
        inbound_obj, det_cls, out = unibox_post_commit
        await _publish_unibox_side_effects(
            db,
            background_tasks=background_tasks,
            event_row=ev,
            inbox=inbox,
            inbound=inbound_obj,
            det_class=det_cls,
            unibox_outcome=out,
        )
    return {
        "ok": (ev.unibox_status == "delivered") and (gmail_result.ok if gmail_result is not None else ev.gmail_forward_status in ("delivered", "disabled", "skipped")),
        "event_id": ev.id,
        "unibox_retried": unibox_retried,
        "gmail_retried": gmail_retried,
        "unibox_status": ev.unibox_status,
        "gmail_forward_status": ev.gmail_forward_status,
        "gmail_forward_last_error": ev.gmail_forward_last_error,
    }
