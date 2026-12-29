"""Tests for guaranteed visible Unsubscribe / Opt-Out footer injection (Toni's bug fix)."""
from __future__ import annotations

from app.unsubscribe_footer import ensure_visible_unsubscribe_footer, has_visible_unsubscribe


def test_html_footer_injected_before_body_close_and_is_idempotent():
    url = "https://app.sellgym.in/u/abc12345token"
    html = "<html><body><p>Hello world</p></body></html>"

    out = ensure_visible_unsubscribe_footer(html, url, is_html=True)
    assert url in out
    assert ">Unsubscribe<" in out
    assert out.index("Unsubscribe") < out.index("</body>")
    assert has_visible_unsubscribe(out, url) is True

    # Calling a second time must NOT duplicate the footer
    out2 = ensure_visible_unsubscribe_footer(out, url, is_html=True)
    assert out2 == out
    assert out2.count("Unsubscribe") == 1


def test_plain_text_footer_injected_and_skips_existing_token():
    url = "https://app.sellgym.in/u/xyz98765token"
    body = "Hi there,\n\nQuick follow-up on our proposal."

    out = ensure_visible_unsubscribe_footer(body, url, is_html=False)
    assert f"Unsubscribe: {url}" in out

    # Already containing any /u/<token> URL is left untouched
    custom = "Hi there,\n\nOpt out here: https://mail.example.com/u/custom99999abc"
    assert ensure_visible_unsubscribe_footer(custom, url, is_html=False) == custom
