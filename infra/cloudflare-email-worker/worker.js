/**
 * Cloudflare Email Routing Worker -> SellGym Inbound Reply Webhook
 *
 * Deploy via Wrangler under zone `sellgym.in` with Email Routing base rule
 * `r@reply.sellgym.in` (and Subaddressing enabled so `r+TOKEN@reply.sellgym.in`
 * matches cleanly) pointing to this Worker (`sellgym-inbound-reply`).
 *
 * Required Cloudflare Worker Secrets / Vars:
 *   SELLGYM_INBOUND_URL    - e.g. "https://app.sellgym.in/api/inbound/reply"
 *   SELLGYM_INBOUND_SECRET - must match SELLGYM_INBOUND_WEBHOOK_SECRET on Render
 */

const MAX_RAW_EMAIL_BYTES = 10 * 1024 * 1024; // 10 MiB raw RFC-822 limit (~14 MiB base64 JSON)
const WEBHOOK_TIMEOUT_MS = 25000;

function toHex(buffer) {
  return Array.from(new Uint8Array(buffer))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

async function sha256Hex(buffer) {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return toHex(digest);
}

async function hmacSha256Hex(secret, message) {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sigBuf = await crypto.subtle.sign("HMAC", key, enc.encode(message));
  return toHex(sigBuf);
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

export default {
  async email(message, env, ctx) {
    const endpoint = (env.SELLGYM_INBOUND_URL || "").trim();
    const secret = (env.SELLGYM_INBOUND_SECRET || "").trim();
    if (!endpoint || !secret) {
      // Missing Worker configuration — throw for retry rather than permanently bouncing valid replies
      throw new Error("SellGym inbound worker misconfigured: missing URL or secret");
    }

    if (message.rawSize && message.rawSize > MAX_RAW_EMAIL_BYTES) {
      message.setReject("Message exceeds 10 MiB limit");
      return;
    }

    const rawBuf = await new Response(message.raw).arrayBuffer();
    if (rawBuf.byteLength > MAX_RAW_EMAIL_BYTES) {
      message.setReject("Message exceeds 10 MiB limit");
      return;
    }

    const msgId = (message.headers.get("message-id") || "").trim();
    const subject = message.headers.get("subject") || "";
    const dateHdr = message.headers.get("date") || "";
    const inReplyTo = message.headers.get("in-reply-to") || "";
    const references = message.headers.get("references") || "";
    const deliveredTo = message.headers.get("delivered-to") || "";

    // Scope event_id per recipient token so multi-recipient sends or reused Message-IDs
    // never collide across different campaigns/tenants while still deduplicating retries.
    const rcptLocal = String(message.to || "").split("@")[0].trim();
    const tokenScope = rcptLocal ? rcptLocal.slice(-24) : "default";
    const baseEventId = msgId || `sha256-${await sha256Hex(rawBuf)}`;
    const scopedEventId = `${tokenScope}:${baseEventId}`.slice(0, 250);

    const payload = JSON.stringify({
      event_id: scopedEventId,
      from: message.from,
      to: message.to,
      envelope_to: message.to,
      delivered_to: deliveredTo,
      subject,
      date: dateHdr,
      message_id: msgId,
      in_reply_to: inReplyTo,
      references,
      raw_mime_b64: arrayBufferToBase64(rawBuf),
    });

    const timestamp = String(Math.floor(Date.now() / 1000));
    const sigHex = await hmacSha256Hex(secret, `${timestamp}.${payload}`);

    let resp;
    try {
      resp = await fetch(endpoint, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-SellGym-Provider": "cloudflare",
          "X-SellGym-Timestamp": timestamp,
          "X-SellGym-Signature": `sha256=${sigHex}`,
        },
        body: payload,
        signal: AbortSignal.timeout(WEBHOOK_TIMEOUT_MS),
      });
    } catch (err) {
      // Transient network / timeout failure -> throw so Cloudflare retries with backoff
      throw new Error(`SellGym inbound webhook transport error: ${err?.name || "fetch_failed"}`);
    }

    if (resp.ok) {
      return;
    }

    // Genuine permanent payload rejections only (do NOT bounce prospect on transient/config errors)
    if (resp.status === 400 || resp.status === 413) {
      console.error(`SellGym inbound permanent payload rejection HTTP ${resp.status}`);
      message.setReject(`Message rejected by inbound processor (${resp.status})`);
      return;
    }

    // Transient failures (408, 429, 5xx) or rollout/auth mismatch (401, 403, 404, 405):
    // throw without calling setReject() so Cloudflare retries without sending false prospect DSN bounces.
    console.error(`SellGym inbound temporary/non-2xx failure HTTP ${resp.status}`);
    throw new Error(`SellGym inbound webhook returned HTTP ${resp.status}`);
  },
};
