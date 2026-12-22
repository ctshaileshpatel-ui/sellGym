/**
 * Cloudflare Email Routing Worker -> SellGym Inbound Reply Webhook
 *
 * Deploy via Wrangler under zone `sellgym.in` with Email Routing catch-all
 * or address prefix rule for `@reply.sellgym.in` pointing to this Worker.
 *
 * Required Cloudflare Worker Secrets / Vars:
 *   SELLGYM_INBOUND_URL    - e.g. "https://app.sellgym.in/api/inbound/reply"
 *   SELLGYM_INBOUND_SECRET - must match SELLGYM_INBOUND_WEBHOOK_SECRET on Render
 */

const MAX_FORWARD_BYTES = 10 * 1024 * 1024; // 10 MiB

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
  return Array.from(new Uint8Array(sigBuf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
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
    const endpoint = env.SELLGYM_INBOUND_URL;
    const secret = env.SELLGYM_INBOUND_SECRET;
    if (!endpoint || !secret) {
      message.setReject("Inbound webhook misconfigured");
      return;
    }

    if (message.rawSize && message.rawSize > MAX_FORWARD_BYTES) {
      message.setReject("Message exceeds 10 MiB limit");
      return;
    }

    const rawBuf = await new Response(message.raw).arrayBuffer();
    if (rawBuf.byteLength > MAX_FORWARD_BYTES) {
      message.setReject("Message exceeds 10 MiB limit");
      return;
    }

    const msgId = message.headers.get("message-id") || "";
    const subject = message.headers.get("subject") || "";
    const dateHdr = message.headers.get("date") || "";
    const inReplyTo = message.headers.get("in-reply-to") || "";
    const references = message.headers.get("references") || "";

    const payload = JSON.stringify({
      event_id: msgId || crypto.randomUUID(),
      from: message.from,
      to: message.to,
      envelope_to: message.to,
      subject,
      date: dateHdr,
      message_id: msgId,
      in_reply_to: inReplyTo,
      references,
      raw_mime_b64: arrayBufferToBase64(rawBuf),
    });

    const timestamp = String(Math.floor(Date.now() / 1000));
    const sigHex = await hmacSha256Hex(secret, `${timestamp}.${payload}`);

    const resp = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-SellGym-Provider": "cloudflare",
        "X-SellGym-Timestamp": timestamp,
        "X-SellGym-Signature": `sha256=${sigHex}`,
      },
      body: payload,
    });

    if (!resp.ok && resp.status >= 500) {
      // Throwing triggers Cloudflare Email Routing retry backoff
      throw new Error(`SellGym inbound webhook returned ${resp.status}`);
    }
  },
};
