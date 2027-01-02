"""Guaranteed visible Unsubscribe / Opt-Out footer injection for outbound emails.

Prevents the compliance/trust failure where ``List-Unsubscribe`` header is set
but human recipients see no clickable opt-out link in the email body.
Idempotent: if ``unsub_url`` or an existing ``/u/`` link is already present,
the body is returned unchanged.
"""
from __future__ import annotations

import html as _html
import re

_EXISTING_UNSUB_RE = re.compile(r"/u/[A-Za-z0-9_-]{8,}", re.I)
_BODY_CLOSE_RE = re.compile(r"</body\s*>", re.I)


def has_visible_unsubscribe(body: str, unsub_url: str) -> bool:
    if not body:
        return False
    if unsub_url and unsub_url in body:
        return True
    if _EXISTING_UNSUB_RE.search(body):
        return True
    return False


def ensure_visible_unsubscribe_footer(
    body: str,
    unsub_url: str,
    *,
    is_html: bool = False,
    powered_by_url: str | None = None,
) -> str:
    """Append a subtle, compliant opt-out footer (and optional sellGym badge) if *body* lacks one."""
    if not unsub_url or not str(unsub_url).strip():
        return body
    url = str(unsub_url).strip()
    if has_visible_unsubscribe(body or "", url):
        return body

    p_url = (powered_by_url or "").strip()

    if is_html:
        safe_url = _html.escape(url, quote=True)
        powered_html = ""
        if p_url:
            safe_p = _html.escape(p_url, quote=True)
            powered_html = (
                f' &middot; <a href="{safe_p}" style="color:#64748b;text-decoration:none;">'
                'Sent safely with <strong style="color:#062056;">sellGym</strong></a>'
            )
        footer_html = (
            '\n<div style="margin-top:24px;padding-top:12px;border-top:1px solid #e2e8f0;'
            'font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Arial,sans-serif;'
            'font-size:11px;line-height:1.5;color:#64748b;text-align:center;">'
            'Don&#39;t want to receive future emails from us? '
            f'<a href="{safe_url}" style="color:#475569;text-decoration:underline;">Unsubscribe</a>'
            f'{powered_html}'
            '</div>\n'
        )
        m = _BODY_CLOSE_RE.search(body or "")
        if m:
            idx = m.start()
            return body[:idx] + footer_html + body[idx:]
        return (body or "") + footer_html

    # Plain text email
    sep = "\n\n" if (body or "").strip() else ""
    powered_txt = f"\nSent safely with sellGym: {p_url}" if p_url else ""
    return f"{(body or '').rstrip()}{sep}---\nDon't want these emails? Unsubscribe: {url}{powered_txt}"
