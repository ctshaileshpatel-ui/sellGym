"""PayPal REST API integration (OAuth 2.0, Orders v2, Webhook Verification).

Coexists cleanly with Razorpay inside the existing ``payments``,
``payment_receipts``, and ``billing_webhook_events`` tables — zero duplicate
subscription tables and zero credentials exposed to the frontend.

Production safety:
- Uses ``https://api-m.paypal.com`` strictly when ``PAYPAL_MODE=live``.
- Uses ``https://api-m.sandbox.paypal.com`` strictly when ``PAYPAL_MODE=sandbox``.
- ``PAYPAL_CHECKOUT_ENABLED`` defaults to ``False`` so live checkout stays hidden
  and blocked until explicitly authorized.
- Never activates plans from frontend redirects alone; every capture is verified
  against PayPal's API and exact USD plan amount.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Optional

import httpx
from fastapi import HTTPException

from app.billing import PLAN_CONFIG

log = logging.getLogger("quickly.paypal")

PAYPAL_LIVE_BASE = "https://api-m.paypal.com"
PAYPAL_SANDBOX_BASE = "https://api-m.sandbox.paypal.com"

_TOKEN_CACHE: dict[str, Any] = {
    "token": None,
    "expires_at": 0.0,
    "mode": None,
    "client_id_hash": None,
}
_TOKEN_LOCK = asyncio.Lock()


def _truthy(val: Optional[str]) -> Optional[bool]:
    if val is None or not str(val).strip():
        return None
    norm = str(val).strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    return None


def get_paypal_mode() -> str:
    raw = (os.getenv("PAYPAL_MODE") or "sandbox").strip().lower()
    return "live" if raw == "live" else "sandbox"


def get_paypal_api_base(mode: Optional[str] = None) -> str:
    eff = (mode or get_paypal_mode()).strip().lower()
    return PAYPAL_LIVE_BASE if eff == "live" else PAYPAL_SANDBOX_BASE


def get_paypal_credentials() -> tuple[str, str, str, str]:
    """Return ``(client_id, client_secret, webhook_id, mode)`` from env only."""
    cid = (os.getenv("PAYPAL_CLIENT_ID") or "").strip()
    csec = (os.getenv("PAYPAL_CLIENT_SECRET") or "").strip()
    wh = (os.getenv("PAYPAL_WEBHOOK_ID") or "").strip()
    mode = get_paypal_mode()
    return cid, csec, wh, mode


def is_paypal_configured() -> bool:
    cid, csec, _wh, _mode = get_paypal_credentials()
    return bool(cid and csec)


def is_paypal_checkout_enabled() -> bool:
    """Explicit rollout gate — defaults to False until operator enables checkout."""
    override = _truthy(os.getenv("PAYPAL_CHECKOUT_ENABLED"))
    return False if override is None else override


def get_public_paypal_status() -> dict[str, Any]:
    """Safe, secret-free PayPal status payload for frontend & diagnostics."""
    cid, csec, wh, mode = get_paypal_credentials()
    configured = bool(cid and csec)
    enabled = bool(configured and is_paypal_checkout_enabled())
    return {
        "configured": configured,
        "webhook_configured": bool(wh),
        "checkout_enabled": enabled,
        "mode": mode,
        "api_base": get_paypal_api_base(mode),
        "subscriptions_enabled": bool(
            os.getenv("PAYPAL_PLAN_SOLO_MONTHLY")
            and os.getenv("PAYPAL_PLAN_SOLO_YEARLY")
            and os.getenv("PAYPAL_PLAN_AGENCY_MONTHLY")
            and os.getenv("PAYPAL_PLAN_AGENCY_YEARLY")
        ),
    }


def _plan_usd_value(plan_tier: str) -> str:
    plan = PLAN_CONFIG.get(plan_tier)
    if not plan or not plan.get("paid"):
        raise HTTPException(400, f"Invalid paid plan tier '{plan_tier}'")
    cents = int(plan["amount_usd_cents"])
    return f"{cents / 100:.2f}"


async def get_paypal_access_token(*, force_refresh: bool = False) -> str:
    """Fetch & safely cache PayPal OAuth 2.0 client_credentials token."""
    import hashlib

    cid, csec, _wh, mode = get_paypal_credentials()
    if not cid or not csec:
        raise HTTPException(503, "PayPal credentials are not configured on the backend.")

    cid_hash = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:16]
    now_ts = time.time()

    if (
        not force_refresh
        and _TOKEN_CACHE["token"]
        and _TOKEN_CACHE["mode"] == mode
        and _TOKEN_CACHE["client_id_hash"] == cid_hash
        and now_ts < float(_TOKEN_CACHE["expires_at"])
    ):
        return str(_TOKEN_CACHE["token"])

    async with _TOKEN_LOCK:
        now_ts = time.time()
        if (
            not force_refresh
            and _TOKEN_CACHE["token"]
            and _TOKEN_CACHE["mode"] == mode
            and _TOKEN_CACHE["client_id_hash"] == cid_hash
            and now_ts < float(_TOKEN_CACHE["expires_at"])
        ):
            return str(_TOKEN_CACHE["token"])

        base = get_paypal_api_base(mode)
        url = f"{base}/v1/oauth2/token"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                url,
                auth=(cid, csec),
                data={"grant_type": "client_credentials"},
                headers={"Accept": "application/json", "Accept-Language": "en_US"},
            )
        if resp.status_code >= 400:
            log.error("PayPal OAuth token request failed status=%s mode=%s", resp.status_code, mode)
            raise HTTPException(502, "Could not authenticate with PayPal API.")

        data = resp.json()
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise HTTPException(502, "PayPal OAuth response missing access_token.")

        expires_in = max(60, int(data.get("expires_in") or 3600))
        _TOKEN_CACHE["token"] = token
        _TOKEN_CACHE["expires_at"] = time.time() + expires_in - 60
        _TOKEN_CACHE["mode"] = mode
        _TOKEN_CACHE["client_id_hash"] = cid_hash
        return token


async def create_paypal_order(
    *,
    plan_tier: str,
    user_id: int,
    return_url: str,
    cancel_url: str,
    request_id: str,
) -> dict[str, Any]:
    """Create a PayPal Orders v2 order for exact USD plan pricing."""
    plan = PLAN_CONFIG.get(plan_tier)
    if not plan or not plan.get("paid"):
        raise HTTPException(400, f"Invalid paid plan tier '{plan_tier}'")

    usd_value = _plan_usd_value(plan_tier)
    token = await get_paypal_access_token()
    base = get_paypal_api_base()

    payload = {
        "intent": "CAPTURE",
        "purchase_units": [
            {
                "reference_id": plan_tier,
                "custom_id": str(int(user_id)),
                "description": f"sellGym {plan['name']} ({plan['duration_days']} days)",
                "amount": {
                    "currency_code": "USD",
                    "value": usd_value,
                },
            }
        ],
        "payment_source": {
            "paypal": {
                "experience_context": {
                    "brand_name": "sellGym",
                    "landing_page": "LOGIN",
                    "shipping_preference": "NO_SHIPPING",
                    "user_action": "PAY_NOW",
                    "return_url": return_url,
                    "cancel_url": cancel_url,
                }
            }
        },
    }

    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            f"{base}/v2/checkout/orders",
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "PayPal-Request-Id": request_id[:108],
            },
        )
    if resp.status_code >= 400:
        log.error("PayPal create order failed status=%s plan=%s", resp.status_code, plan_tier)
        raise HTTPException(502, "PayPal order creation failed.")

    data = resp.json()
    order_id = str(data.get("id") or "").strip()
    if not order_id:
        raise HTTPException(502, "PayPal order response missing order ID.")

    approve_url = ""
    for link in data.get("links") or []:
        if link.get("rel") in ("approve", "payer-action"):
            approve_url = str(link.get("href") or "")
            break

    return {
        "order_id": order_id,
        "status": str(data.get("status") or ""),
        "approve_url": approve_url,
        "amount_usd": usd_value,
        "currency": "USD",
        "raw": data,
    }


async def get_paypal_order(order_id: str) -> dict[str, Any]:
    """Fetch order state directly from PayPal's API (source of truth)."""
    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(
            f"{base}/v2/checkout/orders/{order_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    if resp.status_code >= 400:
        log.error("PayPal get order failed status=%s order_id=%s", resp.status_code, order_id)
        raise HTTPException(502, "Could not verify PayPal order status.")
    return resp.json()


async def capture_paypal_order(order_id: str, *, request_id: str) -> dict[str, Any]:
    """Capture an approved PayPal order idempotently and return API response."""
    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            f"{base}/v2/checkout/orders/{order_id}/capture",
            json={},
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "PayPal-Request-Id": request_id[:108],
            },
        )
    if resp.status_code >= 400:
        log.error("PayPal capture order failed status=%s order_id=%s", resp.status_code, order_id)
        raise HTTPException(502, "PayPal payment capture failed.")
    return resp.json()


def extract_capture_details(order_payload: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized capture info from a PayPal Orders v2 capture/get payload."""
    order_id = str(order_payload.get("id") or "")
    order_status = str(order_payload.get("status") or "").upper()
    purchase_units = order_payload.get("purchase_units") or []
    pu = purchase_units[0] if purchase_units else {}
    custom_id = str(pu.get("custom_id") or "").strip()
    reference_id = str(pu.get("reference_id") or "").strip()
    captures = ((pu.get("payments") or {}).get("captures") or [])
    cap = captures[0] if captures else {}
    cap_id = str(cap.get("id") or "").strip()
    cap_status = str(cap.get("status") or "").upper()
    amt = cap.get("amount") or pu.get("amount") or {}
    currency = str(amt.get("currency_code") or "").upper()
    val_str = str(amt.get("value") or "").strip()
    cents = 0
    if val_str:
        try:
            cents = int(round(float(val_str) * 100))
        except ValueError:
            cents = 0
    return {
        "order_id": order_id,
        "order_status": order_status,
        "capture_id": cap_id,
        "capture_status": cap_status,
        "amount_usd_cents": cents,
        "currency": currency,
        "custom_id": custom_id,
        "reference_id": reference_id,
    }


async def verify_paypal_webhook_signature(
    *,
    headers: dict[str, str],
    event_body: dict[str, Any],
) -> bool:
    """Verify PayPal webhook signature using PayPal's official verification API.

    Fails closed when ``PAYPAL_WEBHOOK_ID`` is missing or headers are incomplete.
    """
    _cid, _csec, webhook_id, _mode = get_paypal_credentials()
    if not webhook_id:
        log.warning("PayPal webhook rejected: PAYPAL_WEBHOOK_ID not configured")
        return False

    h_low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    required = (
        "paypal-auth-algo",
        "paypal-cert-url",
        "paypal-transmission-id",
        "paypal-transmission-sig",
        "paypal-transmission-time",
    )
    if any(not h_low.get(k) for k in required):
        log.warning("PayPal webhook rejected: missing required signature headers")
        return False

    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    verify_payload = {
        "auth_algo": h_low["paypal-auth-algo"],
        "cert_url": h_low["paypal-cert-url"],
        "transmission_id": h_low["paypal-transmission-id"],
        "transmission_sig": h_low["paypal-transmission-sig"],
        "transmission_time": h_low["paypal-transmission-time"],
        "webhook_id": webhook_id,
        "webhook_event": event_body,
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{base}/v1/notifications/verify-webhook-signature",
            json=verify_payload,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
    if resp.status_code >= 400:
        log.warning("PayPal webhook signature verification API failed status=%s", resp.status_code)
        return False
    status = str((resp.json() or {}).get("verification_status") or "").upper()
    return status == "SUCCESS"


# ---------------------------------------------------------------------------
# Refund classification (partial vs full) & Subscriptions API (gated)
# ---------------------------------------------------------------------------

PAYPAL_PLAN_ENV_KEYS: dict[str, str] = {
    "solo_monthly": "PAYPAL_PLAN_SOLO_MONTHLY",
    "solo_yearly": "PAYPAL_PLAN_SOLO_YEARLY",
    "agency_monthly": "PAYPAL_PLAN_AGENCY_MONTHLY",
    "agency_yearly": "PAYPAL_PLAN_AGENCY_YEARLY",
}


def get_paypal_plan_id(plan_tier: str) -> str:
    env_name = PAYPAL_PLAN_ENV_KEYS.get((plan_tier or "").strip().lower(), "")
    return (os.getenv(env_name) or "").strip() if env_name else ""


def get_tier_by_paypal_plan_id(plan_id: Optional[str]) -> Optional[str]:
    target = (plan_id or "").strip()
    if not target:
        return None
    for tier in PAYPAL_PLAN_ENV_KEYS:
        if get_paypal_plan_id(tier) == target:
            return tier
    return None


def is_paypal_subscriptions_enabled() -> bool:
    return all(bool(get_paypal_plan_id(t)) for t in PAYPAL_PLAN_ENV_KEYS)


def extract_refund_details(resource: dict[str, Any], expected_cents: int) -> dict[str, Any]:
    """Classify a PayPal refund/reversal resource as full vs partial.

    A partial refund MUST NOT automatically revoke an active customer's plan.
    """
    refund_id = str((resource or {}).get("id") or "").strip()
    amt = (resource or {}).get("amount") or {}
    currency = str(amt.get("currency_code") or "").upper()
    val_str = str(amt.get("value") or "").strip()
    refunded_cents = 0
    if val_str:
        try:
            refunded_cents = int(round(float(val_str) * 100))
        except ValueError:
            refunded_cents = 0
    is_partial = bool(refunded_cents > 0 and expected_cents > 0 and refunded_cents < expected_cents)
    return {
        "refund_id": refund_id,
        "currency": currency,
        "refunded_cents": refunded_cents,
        "is_partial": is_partial,
    }


async def check_paypal_live_connectivity() -> dict[str, Any]:
    """Read-only diagnostic: verify OAuth 2.0 + Subscriptions API eligibility (zero charges)."""
    status = get_public_paypal_status()
    result: dict[str, Any] = {
        **status,
        "oauth_ok": False,
        "oauth_error": None,
        "subscriptions_api_accessible": False,
        "subscriptions_probe_status": None,
        "configured_plans": {t: bool(get_paypal_plan_id(t)) for t in PAYPAL_PLAN_ENV_KEYS},
    }
    if not status["configured"]:
        result["oauth_error"] = "PAYPAL_CLIENT_ID or PAYPAL_CLIENT_SECRET missing"
        return result

    try:
        token = await get_paypal_access_token(force_refresh=True)
        result["oauth_ok"] = True
    except HTTPException as exc:
        result["oauth_error"] = str(exc.detail)
        return result
    except Exception as exc:
        result["oauth_error"] = type(exc).__name__
        return result

    base = get_paypal_api_base()
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{base}/v1/billing/plans?page_size=1&page=1",
                headers={"Authorization": f"Bearer {token}"},
            )
        result["subscriptions_probe_status"] = int(resp.status_code)
        result["subscriptions_api_accessible"] = resp.status_code == 200
    except Exception as exc:
        result["subscriptions_probe_status"] = type(exc).__name__
    return result


async def create_paypal_subscription(
    *,
    plan_tier: str,
    user_id: int,
    return_url: str,
    cancel_url: str,
    request_id: str,
) -> dict[str, Any]:
    """Create a PayPal Billing Subscription (only when real Plan IDs are configured)."""
    pp_plan_id = get_paypal_plan_id(plan_tier)
    if not pp_plan_id:
        raise HTTPException(503, f"PayPal recurring plan ID is not configured for '{plan_tier}'.")

    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    payload = {
        "plan_id": pp_plan_id,
        "custom_id": str(int(user_id)),
        "application_context": {
            "brand_name": "sellGym",
            "user_action": "SUBSCRIBE_NOW",
            "shipping_preference": "NO_SHIPPING",
            "return_url": return_url,
            "cancel_url": cancel_url,
        },
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            f"{base}/v1/billing/subscriptions",
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "PayPal-Request-Id": request_id[:108],
            },
        )
    if resp.status_code >= 400:
        log.error("PayPal create subscription failed status=%s plan=%s", resp.status_code, plan_tier)
        raise HTTPException(502, "PayPal subscription creation failed (verify recurring eligibility on this account).")
    data = resp.json()
    sub_id = str(data.get("id") or "").strip()
    approve_url = ""
    for link in data.get("links") or []:
        if link.get("rel") == "approve":
            approve_url = str(link.get("href") or "")
            break
    return {"subscription_id": sub_id, "status": str(data.get("status") or ""), "approve_url": approve_url, "raw": data}


async def get_paypal_subscription(subscription_id: str) -> dict[str, Any]:
    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(
            f"{base}/v1/billing/subscriptions/{subscription_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
    if resp.status_code >= 400:
        log.error("PayPal get subscription failed status=%s", resp.status_code)
        raise HTTPException(502, "Could not verify PayPal subscription status.")
    return resp.json()


async def cancel_paypal_subscription(subscription_id: str, reason: str = "Cancelled by customer") -> bool:
    token = await get_paypal_access_token()
    base = get_paypal_api_base()
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            f"{base}/v1/billing/subscriptions/{subscription_id}/cancel",
            json={"reason": reason[:120]},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
    return resp.status_code in (200, 204)

