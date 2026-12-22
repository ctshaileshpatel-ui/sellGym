# SellGym Gmail Send-Only & Inbound Reply Routing Guide

This document describes the staging architecture implemented on branch `feat/gmail-send-only-inbound-reply` to eliminate `https://www.googleapis.com/auth/gmail.readonly` while keeping 100% of SellGym's campaign sending, follow-up stopping, Unibox conversations, notifications, AI reply classification, and bounce/unsubscribe handling intact.

---

## 1. Architecture Summary

| Flow | Previous (`main`) | Staging (`feat/gmail-send-only-inbound-reply`) |
|---|---|---|
| Gmail Inbox OAuth scopes | `gmail.send` + `gmail.readonly` | `https://www.googleapis.com/auth/gmail.send` + `openid` + `email` |
| OAuth mailbox email lookup | Gmail `users.getProfile` (`gmail.readonly`) | Google OpenID Connect UserInfo / `id_token` |
| Gmail API outbound send | `messages.send()` + `messages.get()` | `messages.send()` only (RFC-2822 `Message-ID` preserved locally) |
| Gmail token health probe | `users/me/profile` | OAuth `tokeninfo` for send-only accounts (`users/me/profile` only for legacy read tokens) |
| Prospect reply capture | Periodic Gmail `history.list` / `messages.list` sync | Cryptographic `Reply-To: r+<token>@reply.sellgym.in` -> Cloudflare Email Worker -> `POST /api/inbound/reply` |
| Unibox storage | `GmailThread` / `GmailMessage` | Same `GmailThread` / `GmailMessage` tables (`source="inbound_reply"` vs `"gmail_sync"`) |

---

## 2. Inbound Email Provider Evaluation & Estimated Monthly Cost

All webhook logic is isolated behind `InboundEmailAdapter` (`app/inbound_providers.py`). Only the DNS MX target and Worker/adapter config change if you switch providers.

| Provider | Role | Max Payload | Retries / Reliability | Free Tier & Estimated Paid Cost | Recommendation |
|---|---|---|---|---|---|
| **Cloudflare Email Routing + Workers** (`sellgym.in` already on Cloudflare DNS) | MX termination + Worker forwards raw MIME signed via HMAC-SHA256 | 25 MiB Cloudflare limit (capped at 10 MiB raw email in Worker; 15 MiB JSON body on backend for base64 headroom) | Throwing on `408`/`429`/`5xx`/transport errors triggers Cloudflare automatic delivery retries; `400`/`413` permanently reject | Email Routing is free; Workers Free = 100k req/day; Workers Paid = **$5/mo** (10M req/mo) | **Recommended Primary** |
| **Postmark Inbound** | Managed inbound webhook JSON parser | 10 MB | Up to 10 retries | $15/mo for 10,000 emails | Easy secondary adapter |
| **Mailgun Inbound Routes** | Managed MIME/parsed webhook | 25 MB | 8-hour exponential retry | $35/mo+ Foundation | Easy secondary adapter |
| **Resend Inbound / AWS SES** | Enterprise/custom receipt | 40 MB (SES raw S3) | Custom SNS/SQS | ~$0.10 per 1,000 emails (SES) + Lambda/S3 | Good high-volume option |

**Estimated Infrastructure Cost for SellGym Inbound Replies:**
- `< 100,000` inbound replies/day: **$0/month** on Cloudflare Workers Free plan.
- High-scale (>100k/day or higher CPU/memory limits): **$5/month** Cloudflare Workers Paid.

---

## 3. Cloudflare Subdomain DNS & Email Worker Setup (`reply.sellgym.in`)

1. **Enable Email Routing on Subdomain `reply.sellgym.in`:**
   - Open Cloudflare Dashboard -> Zone `sellgym.in` -> **Email -> Email Routing -> Settings**.
   - Add custom subdomain / enable Email Routing for `reply.sellgym.in` and add the Cloudflare-provided MX + SPF TXT records strictly on the `reply` subdomain (do **NOT** overwrite root `@` `sellgym.in` MX records if you receive mail elsewhere).
2. **Deploy the Worker (`infra/cloudflare-email-worker/worker.js`):**
   - Copy `infra/cloudflare-email-worker/wrangler.toml.example` to `wrangler.toml`.
   - Generate a 32+ byte random secret:
     ```bash
     openssl rand -hex 32
     ```
   - Upload secret & deploy:
     ```bash
     cd infra/cloudflare-email-worker
     npx wrangler secret put SELLGYM_INBOUND_SECRET
     npx wrangler deploy
     ```
3. **Create Base Custom Address Rule `r@reply.sellgym.in` + Enable Subaddressing:**
   - Ensure **Subaddressing** (`user+tag` matching) is **enabled** under Cloudflare Email Routing Settings (subdomain catch-all rules are unsupported on Cloudflare, whereas subaddressing routes `r+<TOKEN>@reply.sellgym.in` to base rule `r@reply.sellgym.in` while preserving full `message.to` for the Worker).
   - Create custom address rule: `r@reply.sellgym.in` -> **Send to Worker: `sellgym-inbound-reply`** (automatically managed by top-level `addresses = ["r@reply.sellgym.in"]` in Wrangler v4.113.0+).

---

## 4. Environment Variables (Staging & Production)

| Variable | Default / Value | Purpose |
|---|---|---|
| `SELLGYM_GMAIL_SCOPE_MODE` | `send_only` | Controls OAuth connect scopes (`send_only` vs `legacy_read_send` rollback) |
| `SELLGYM_INBOUND_REPLY_ENABLED` | `true` | Attaches cryptographic `Reply-To` addresses on outbound emails |
| `SELLGYM_INBOUND_REPLY_DOMAIN` | `reply.sellgym.in` | Reply-To domain |
| `SELLGYM_INBOUND_WEBHOOK_SECRET` | `<32+ byte secret>` | Shared HMAC-SHA256 secret matching Cloudflare Worker `SELLGYM_INBOUND_SECRET` |
| `SELLGYM_INBOUND_MAX_BYTES` | `15728640` (15 MiB) | Maximum HTTP webhook JSON size (handles 10 MiB raw MIME + ~33% base64 expansion) before returning `413` |
| `SELLGYM_INBOUND_MAX_RAW_BYTES` | `10485760` (10 MiB) | Maximum decoded raw RFC-822 email size before returning `413` |
| `SELLGYM_INBOUND_MAX_SKEW_SECONDS` | `300` | HMAC timestamp replay protection window (seconds) |
| `SELLGYM_REPLY_TOKEN_TTL_DAYS` | `365` | Expiration TTL for reply routing tokens |
| `SELLGYM_INBOUND_REPLY_FOR_LEGACY_GMAIL` | `false` | Optional flag to route legacy `gmail.readonly` inboxes through `reply.sellgym.in` |

---

## 5. Threading Behavior & Limitations Under `gmail.send`

- **Email Threading:** Outbound follow-ups set `threadId` (Gmail API), `In-Reply-To`, `References`, and identical `Subject: Re: ...` headers. Prospects replying from Gmail/Outlook/Apple Mail reply in the same thread and address `Reply-To: r+<token>@reply.sellgym.in`.
- **Gmail `messages.get()` removal:** Because `gmail.send` does not permit `messages.get()`, SellGym generates and persists a valid RFC-2822 `Message-ID` locally alongside Gmail's returned `threadId` and `gmail_message_id`. If Gmail rewrites the outer SMTP `Message-ID`, `threadId` + cryptographic `Reply-To` correlation (`ReplyRoutingToken`) ensure Unibox and `stop_on_reply` remain 100% deterministic.
- **Unibox Scope Boundary:** Unibox shows campaign outbound messages and prospect replies received via `reply.sellgym.in` (`source="inbound_reply"`), plus historical synced threads (`source="gmail_sync"`). Unrelated personal inbox emails are never read or stored.

---

## 6. Safe Zero-Data-Loss Production Rollout & Rollback Plan

1. **Deploy Code + Lock-Safe Additive DB Migration First:**
   - Startup executes `information_schema`-guarded `CREATE TABLE IF NOT EXISTS reply_routing_token`, `inbound_webhook_event`, and `ALTER TABLE gmail_message ADD COLUMN IF NOT EXISTS source / inbound_event_id`.
   - Zero existing `GmailAccount`, `GmailThread`, `GmailMessage`, `LeadReply`, `EmailLog`, or `QueueSlot` data is modified or dropped.
2. **Verify Staging End-to-End First:**
   - Connect a fresh Gmail account on staging -> verify Google consent prompt shows **only** "Send email on your behalf" + identity (`openid`, `email`).
   - Run a 2-step test campaign -> confirm `Reply-To: r+<token>@reply.sellgym.in` header on delivered email -> reply from prospect inbox -> verify Unibox thread, notification, `LeadReply`, and cancellation of Step 2.
3. **Production Cutover:**
   - Configure DNS MX + Worker on `reply.sellgym.in`, set `SELLGYM_INBOUND_WEBHOOK_SECRET` on Render, then deploy `main`.
   - Existing legacy Gmail accounts continue working uninterrupted via legacy tokens until disconnected/reconnected (zero forced downtime).
4. **Immediate Rollback (<2 minutes, zero data loss):**
   - Set `SELLGYM_GMAIL_SCOPE_MODE=legacy_read_send` on Render and redeploy/restart. New OAuth flows revert immediately to `gmail.send gmail.readonly`, while any `inbound_reply` records already in `gmail_message` remain readable in Unibox.

---

## 7. Google OAuth Verification Submission Notes

- **Requested Scopes After Migration:**
  - App Login (`app_oauth.py`): `openid`, `email`, `profile` (non-sensitive)
  - Gmail Inbox Connect (`gmail_oauth.py`): `https://www.googleapis.com/auth/gmail.send`, `openid`, `email`
- **Removed Scopes:** `https://www.googleapis.com/auth/gmail.readonly`, `https://www.googleapis.com/auth/gmail.modify`, `https://mail.google.com/`
- **Scope Justification Summary for Google Console:**
  > SellGym requests `https://www.googleapis.com/auth/gmail.send` strictly to allow users to send outbound email campaign messages and direct replies they author inside SellGym on their behalf. SellGym does not request `gmail.readonly` or read users' personal Gmail mailboxes; prospect replies to campaigns are routed back to SellGym via dedicated campaign `Reply-To` headers on our inbound domain (`reply.sellgym.in`).
