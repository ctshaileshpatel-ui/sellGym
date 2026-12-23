"""Public inbound reply webhook router (provider-independent, HMAC-protected).

Receives prospect replies routed to ``r+<token>@reply.sellgym.in`` from
Cloudflare Email Workers (or any compatible ``InboundEmailAdapter``) and
triggers immediate, atomic sequence-stopping + Unibox mirroring + notifications.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.inbound_providers import (
    InboundAuthError,
    InboundPayloadError,
    InboundPayloadTooLargeError,
    NormalizedInboundEmail,
    classify_deterministic_reply,
    get_inbound_adapter,
    get_inbound_webhook_secret,
    get_max_inbound_bytes,
)
from app.models import (
    Campaign,
    CampaignLead,
    EmailLog,
    GmailMessage,
    GmailThread,
    InboundWebhookEvent,
    Inbox,
    Lead,
    LeadReply,
    QueueSlot,
)
from app.reply_routing import extract_reply_tokens_from_addresses, resolve_reply_routing_token
from app.rate_limit import limiter
from app.time import utcnow

log = logging.getLogger("quickly.inbound_router")

router = APIRouter(tags=["inbound-email"])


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
    token_row,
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


@router.post("/api/inbound/reply")
@limiter.exempt
async def receive_inbound_reply(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Receive an inbound prospect email forwarded by the inbound email router."""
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

    # 3. Idempotency reserve
    dup_row = await db.execute(
        select(InboundWebhookEvent).where(
            InboundWebhookEvent.provider == inbound.provider,
            InboundWebhookEvent.external_event_id == inbound.external_event_id,
        )
    )
    if dup_row.scalar_one_or_none() is not None:
        return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)

    event_row = InboundWebhookEvent(
        provider=inbound.provider,
        external_event_id=inbound.external_event_id,
        rfc_message_id_hash=rfc_msg_hash,
        payload_hash=payload_hash,
        status="received",
        received_at=utcnow(),
    )
    db.add(event_row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)

    # 4. Extract & validate cryptographic Reply-To routing token (constant-surface ignored response)
    candidate_tokens = extract_reply_tokens_from_addresses(inbound.recipient_candidates)
    token_row, inbox, token_hash = await resolve_reply_routing_token(db, candidate_tokens)
    event_row.routing_token_hash = token_hash

    if token_row is None or inbox is None:
        event_row.status = "ignored"
        event_row.error_detail = "unknown_or_inactive_routing_token"
        event_row.processed_at = utcnow()
        await db.commit()
        return JSONResponse({"ok": True, "status": "ignored"}, status_code=202)

    event_row.inbox_id = inbox.id

    # Secondary deduplication on (inbox_id, rfc_message_id_hash) or payload_hash
    if rfc_msg_hash:
        prior_msg_res = await db.execute(
            select(InboundWebhookEvent.id).where(
                InboundWebhookEvent.id != event_row.id,
                InboundWebhookEvent.inbox_id == inbox.id,
                InboundWebhookEvent.rfc_message_id_hash == rfc_msg_hash,
                InboundWebhookEvent.status == "processed",
            ).limit(1)
        )
        if prior_msg_res.scalar_one_or_none() is not None:
            event_row.status = "duplicate"
            event_row.processed_at = utcnow()
            await db.commit()
            return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)
    else:
        prior_payload_res = await db.execute(
            select(InboundWebhookEvent.id).where(
                InboundWebhookEvent.id != event_row.id,
                InboundWebhookEvent.inbox_id == inbox.id,
                InboundWebhookEvent.payload_hash == payload_hash,
                InboundWebhookEvent.status == "processed",
            ).limit(1)
        )
        if prior_payload_res.scalar_one_or_none() is not None:
            event_row.status = "duplicate"
            event_row.processed_at = utcnow()
            await db.commit()
            return JSONResponse({"ok": True, "status": "duplicate"}, status_code=200)

    # 5. Deterministic classification & bounce / unsubscribe / reply handling
    det_class = classify_deterministic_reply(inbound)
    event_row.classification = det_class or "reply"

    lead: Lead | None = None
    if token_row.lead_id is not None:
        lead_res = await db.execute(select(Lead).where(Lead.id == token_row.lead_id))
        lead = lead_res.scalar_one_or_none()
        # Cross-tenant guard: Lead owner must match Inbox owner when present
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

    # Ensure monotonic timestamp above existing messages in the thread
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
        _classify_and_notify_bg,
        _find_gmail_message_by_rfc_id,
        _upsert_thread,
        fire_lead_reply_webhook,
        unibox_events,
    )
    from app.webhooks import fire_webhook_event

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

        # Lock affected CampaignLead rows before checking/mutating state so concurrent
        # send workers see the stop state atomically upon commit.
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
                        "error_message": snippet[:300] or inbound.subject,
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
            lead.status = "bounced"
            if locked_cls:
                await db.execute(
                    delete(QueueSlot).where(
                        QueueSlot.campaign_lead_id.in_([c.id for c in locked_cls])
                    )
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
                if existing_rep.scalar_one_or_none() is None:
                    db.add(LeadReply(lead_id=lead.id, campaign_id=cl.campaign_id, replied_at=now))
                    new_lead_reply_recorded = True

                if det_class == "unsubscribed":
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
                    if cl.enrollment_status == "active":
                        cl.enrollment_status = "contacted"
                    if det_class in ("out_of_office", "auto_reply"):
                        cl.interest_status = det_class

                # Delete remaining QueueSlots immediately when unsubscribed or stop_on_reply is active
                if det_class == "unsubscribed" or (camp is None or camp.stop_on_reply):
                    await db.execute(
                        delete(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id)
                    )

            if existing_synced_msg is None or new_lead_reply_recorded:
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

    event_row.status = "processed"
    event_row.processed_at = utcnow()
    await db.commit()

    # Publish SSE event + fire webhooks/notifications + AI classification cleanly post-commit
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

    return JSONResponse(
        {
            "ok": True,
            "status": "processed",
            "classification": event_row.classification,
            "thread_id": thread_id,
        },
        status_code=200,
    )
