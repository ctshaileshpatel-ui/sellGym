"""Comprehensive tests for SellGym Email Design Studio (templates, signatures, personalization, security, tests & quoting)."""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app import login_rate_limit, setup_code
from app.jobs import _render_campaign_step_content
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    EmailSignature,
    EmailTemplate,
    Inbox,
    Lead,
    QueueSlot,
    Sequence,
    SmtpAccount,
)
from app.sender import RenderContext, SendResult
from app.settings_manager import settings
from app.studio_catalog import SOCIAL_PLATFORMS, SYSTEM_EMAIL_TEMPLATES, SYSTEM_SIGNATURE_LAYOUTS
from app.studio_engine import (
    SIGNATURE_MARKER,
    assemble_complete_email,
    build_studio_lead_data,
    detect_missing_variables,
    render_signature_html,
    render_template_html,
    resolve_sequence_studio_payload,
)
from app.studio_sanitizer import sanitize_studio_html, validate_and_optimize_image


@pytest.fixture
def client(engine, monkeypatch):
    from app import database as adb
    from app.main import app
    from app.routers import auth as auth_routes

    monkeypatch.setenv(setup_code.ENV_VAR, "TEST-SETUP-CODE")
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()
    monkeypatch.setattr(auth_routes, "AsyncSessionLocal", adb.AsyncSessionLocal)
    monkeypatch.setattr(settings, "test_mode", False)
    yield TestClient(app)
    setup_code.reset_for_tests()
    login_rate_limit.reset_for_tests()


def _create_tenant(client: TestClient, username: str, email_addr: str) -> tuple[dict, int]:
    client.post(
        "/api/auth/register",
        json={
            "username": "studio_admin",
            "email": "studio_admin@sellgym.in",
            "password": "Password1",
            "setup_code": "TEST-SETUP-CODE",
        },
    )
    res = client.post(
        "/api/auth/signup",
        json={"username": username, "email": email_addr, "password": "Password1"},
    )
    assert res.status_code == 201, res.text
    tok = res.json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    me = client.get("/api/auth/me", headers=hdr)
    assert me.status_code == 200
    return hdr, int(me.json()["id"])


def _make_png_bytes(width: int = 80, height: int = 80, color=(12, 60, 140, 255)) -> bytes:
    img = Image.new("RGBA", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_10_system_templates_distinct_and_accessible(client):
    hdr, _ = _create_tenant(client, "t_tpl", "tpl@sellgym.in")
    res = client.get("/api/studio/templates", headers=hdr)
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 10
    assert len(SYSTEM_EMAIL_TEMPLATES) == 10

    expected_slugs = [
        "pure-minimal",
        "brand-header",
        "split-visual",
        "image-banner",
        "editorial",
        "modular-cards",
        "dual-column",
        "color-blocks",
        "framed-message",
        "creative-illustration",
    ]
    assert [t["slug"] for t in items] == expected_slugs

    animated_templates = [t for t in items if t["has_animation"]]
    assert len(animated_templates) == 4
    for t in animated_templates:
        dj = t["design_json"]
        assert dj.get("static_fallback_image")
        assert dj.get("animated_gif_url")

    # Ensure zero hardcoded sales/promotional/fake SaaS copy inside default system templates
    forbidden_copy = ("northstar", "sellgym", "54.8%", "qualified calls", "issue no.", "executive briefing")
    rendered_set = set()
    for t in items:
        combined_text = f"{t['subject_default']} {t['design_json']}".lower()
        for bad in forbidden_copy:
            assert bad not in combined_text, f"Unexpected hardcoded copy {bad!r} in {t['slug']}"
        html = render_template_html(t["design_json"], base_url="https://app.sellgym.in")
        assert "<script" not in html.lower()
        assert "<table" in html.lower()
        if "<img " in html.lower():
            assert 'alt="' in html.lower()
        rendered_set.add(html)
    assert len(rendered_set) == 10

    # Category filters match 3 + 3 + 4 = 10
    assert len(client.get("/api/studio/templates?category=minimal_editorial", headers=hdr).json()["items"]) == 3
    assert len(client.get("/api/studio/templates?category=structured_modular", headers=hdr).json()["items"]) == 3
    assert len(client.get("/api/studio/templates?category=visual_creative", headers=hdr).json()["items"]) == 4

    # Favorite & Recent tracking
    tpl_id = items[0]["id"]
    fav = client.post(f"/api/studio/templates/{tpl_id}/favorite", json={"is_favorite": True}, headers=hdr)
    assert fav.status_code == 200
    assert fav.json()["is_favorite"] is True

    used = client.post(f"/api/studio/templates/{tpl_id}/mark-used", headers=hdr)
    assert used.status_code == 200
    assert used.json()["last_used_at"] is not None

    res_favs = client.get("/api/studio/templates?favorites_only=true", headers=hdr)
    assert [i["id"] for i in res_favs.json()["items"]] == [tpl_id]

    # Verify nested module/column XSS & unsafe URL sanitization
    bad_nested = client.post(
        "/api/studio/templates",
        json={
            "name": "Bad Nested Module",
            "category": "structured_modular",
            "design_json": {
                "layout_key": "modular_cards",
                "modules": [{"heading": "M1", "cta_url": "javascript:alert(1)", "body_html": "<p>ok</p>"}],
            },
        },
        headers=hdr,
    )
    assert bad_nested.status_code == 422

    bad_col = client.post(
        "/api/studio/templates",
        json={
            "name": "Bad Dual Col",
            "category": "structured_modular",
            "design_json": {
                "layout_key": "dual_column",
                "left_col": {"heading": "L1", "image_url": "javascript:alert(2)"},
            },
        },
        headers=hdr,
    )
    assert bad_col.status_code == 422


def test_10_signature_layouts_and_social_controls():
    assert len(SYSTEM_SIGNATURE_LAYOUTS) == 10
    assert len(SOCIAL_PLATFORMS) == 8

    base_fields = {
        "full_name": "Alex Rivera",
        "job_title": "VP Growth",
        "company": "SellGym",
        "email": "alex@sellgym.in",
        "phone": "+1 415 555 0148",
        "website": "https://www.sellgym.in",
        "location": "San Francisco, CA",
        "description": "Helping B2B teams turn cold outreach into pipeline.",
        "custom_text": "ISO-27001 ready workflow",
        "cta_label": "Book a 15-min Walkthrough",
        "cta_url": "https://www.sellgym.in/demo",
        "photo_url": "/api/studio/public/media/visual-split-editorial.png",
        "logo_url": "/api/studio/public/media/visual-editorial-accent.png",
    }
    socials = {
        p["key"]: {"enabled": True, "url": f"https://example.com/{p['key']}"}
        for p in SOCIAL_PLATFORMS
    }
    socials["x"]["enabled"] = False  # Disabled platform must not render
    socials["custom_links"] = [{"label": "Case Studies", "url": "https://www.sellgym.in/cases", "enabled": True}]

    rendered = set()
    for spec in SYSTEM_SIGNATURE_LAYOUTS:
        sig_html, sig_text = render_signature_html(
            {
                "layout_key": spec["layout_key"],
                "fields_json": base_fields,
                "socials_json": socials,
                "style_json": {
                    "primary_color": "#062056",
                    "accent_color": "#84f500",
                    "text_color": "#1e293b",
                    "icon_style": "rounded_brand",
                    "icon_alignment": "right",
                    "custom_icon_color": "#10b981",
                },
            },
            base_url="https://app.sellgym.in",
        )
        assert "Alex Rivera" in sig_html
        assert SIGNATURE_MARKER in sig_html
        assert "example.com/linkedin" in sig_html
        assert "example.com/x" not in sig_html
        assert "Case Studies" in sig_html
        assert "https://app.sellgym.in/api/studio/public/media/social/linkedin-white.png" in sig_html
        assert "align=\"right\"" in sig_html
        assert "Alex Rivera" in sig_text
        rendered.add(sig_html)

    assert len(rendered) == 10

    # Optional fields omitted cleanly
    minimal_html, minimal_txt = render_signature_html(
        {
            "layout_key": "classic_corporate",
            "fields_json": {"full_name": "Sam Lee", "email": "sam@example.com"},
            "socials_json": {},
            "style_json": {},
        }
    )
    assert "Sam Lee" in minimal_html
    assert "Book a 15-min Walkthrough" not in minimal_html
    assert "None" not in minimal_html
    assert "Sam Lee" in minimal_txt


def test_personalization_variables_fallbacks_and_no_raw_braces():
    lead = Lead(
        email="sarah.chen@northstarlogistics.io",
        name="Sarah Chen",
        custom_data={
            "first_name": "Sarah",
            "last_name": "Chen",
            "company": "Northstar Logistics",
            "title": "Head of Revenue",
            "website": "https://northstarlogistics.io",
        },
    )
    ldata = build_studio_lead_data(
        lead,
        sender_name="Alex Rivera",
        unsubscribe_link="https://app.sellgym.in/unsubscribe/abc",
    )
    ctx = RenderContext()

    tpl = SYSTEM_EMAIL_TEMPLATES[3]["design_json"]  # Premium Sales Pitch
    assembled = assemble_complete_email(
        subject="Quick idea for {{company_name}}, {{first_name}}",
        body=(
            "<p>Hi {{first_name}} {{last_name}}, saw your work at {{company_name}} "
            "({{website}}) as {{job_title}}.</p>"
            "<p>{{random: Quick 2-min question | Curious your take}} — missing: {{custom_missing | fallback value}} "
            "and {{undefined_var}}.</p>"
            "<p><a href=\"{{unsubscribe_link}}\">Unsubscribe</a></p>"
        ),
        is_html=True,
        design_json=tpl,
        signature_data={
            "layout_key": "modern_minimal",
            "fields_json": {"full_name": "{{sender_name}}", "email": "alex@sellgym.in"},
            "socials_json": {},
            "style_json": {},
        },
        lead_data=ldata,
        context=ctx,
        strict_missing=True,
    )
    assert "Sarah" in assembled["subject"]
    assert "Northstar Logistics" in assembled["subject"]
    assert "Head of Revenue" in assembled["html_body"]
    assert "https://northstarlogistics.io" in assembled["html_body"]
    assert "fallback value" in assembled["html_body"]
    assert "https://app.sellgym.in/unsubscribe/abc" in assembled["html_body"]
    assert "Alex Rivera" in assembled["html_body"]
    assert "{{" not in assembled["html_body"]
    assert "{{" not in assembled["subject"]
    assert assembled["html_body"].count(SIGNATURE_MARKER) == 1

    # Missing variable detector finds genuinely absent lead fields
    sparse_lead = Lead(email="bob@acme.io", name="", custom_data={})
    missing = detect_missing_variables(
        [SimpleNamespace(subject="", body="Hi {{first_name}}, at {{company_name}} {{job_title}} {{random: a | b}}")],
        [sparse_lead],
    )
    assert set(missing["variables_used"]) == {"first_name", "company_name", "job_title"}
    assert missing["leads_affected"] == 1
    assert missing["missing_counts"]["company_name"] == 1


def test_sanitizer_image_validation_and_tenant_isolation(client):
    dirty = (
        '<p onclick="alert(1)">Hello <script>evil()</script>'
        '<svg onload="xss()"></svg>'
        '<a href="javascript:alert(2)">bad link</a>'
        '<a href="https://www.sellgym.in">good link</a>'
        '<div data-sellgym-signature-slot="1"></div></p>'
    )
    cleaned = sanitize_studio_html(dirty)
    assert "<script" not in cleaned.lower()
    assert "onclick" not in cleaned.lower()
    assert "onload" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "<svg" not in cleaned.lower()
    assert "https://www.sellgym.in" in cleaned
    assert "data-sellgym-signature-slot" in cleaned

    # Reject SVG disguised as PNG
    with pytest.raises(ValueError):
        validate_and_optimize_image(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "bad.png")

    # Reject oversized files (>750KB)
    with pytest.raises(ValueError):
        validate_and_optimize_image(b"x" * (760 * 1024), "huge.png")

    # Accept valid PNG and serve publicly
    hdr_a, _ = _create_tenant(client, "tenant_a", "a@sellgym.in")
    hdr_b, _ = _create_tenant(client, "tenant_b", "b@sellgym.in")

    up = client.post(
        "/api/studio/assets",
        files={"file": ("logo.png", _make_png_bytes(), "image/png")},
        data={"kind": "logo"},
        headers=hdr_a,
    )
    assert up.status_code == 201, up.text
    asset_url = up.json()["url"]
    pub_res = client.get(asset_url)
    assert pub_res.status_code == 200
    assert pub_res.headers["content-type"].startswith("image/png")

    # Reject javascript: URL in signature social field
    bad_sig = client.post(
        "/api/studio/signatures",
        json={
            "name": "XSS Sig",
            "layout_key": "classic_corporate",
            "fields_json": {"full_name": "Attacker"},
            "socials_json": {"linkedin": {"enabled": True, "url": "javascript:alert(1)"}},
        },
        headers=hdr_a,
    )
    assert bad_sig.status_code in (400, 422)

    # Create private custom template & signature under Tenant A
    tpl_a = client.post(
        "/api/studio/templates",
        json={"name": "Tenant A Pitch", "category": "minimal_editorial", "design_json": SYSTEM_EMAIL_TEMPLATES[0]["design_json"]},
        headers=hdr_a,
    )
    assert tpl_a.status_code == 201
    tpl_id = tpl_a.json()["id"]

    sig_a = client.post(
        "/api/studio/signatures",
        json={
            "name": "Tenant A Sig",
            "layout_key": "modern_minimal",
            "fields_json": {"full_name": "Alice A", "email": "alice@a.com"},
            "socials_json": {"linkedin": {"enabled": True, "url": "https://linkedin.com/in/alice"}},
            "is_default": True,
        },
        headers=hdr_a,
    )
    assert sig_a.status_code == 201
    sig_id = sig_a.json()["id"]

    # Tenant B cannot access, mutate, or delete Tenant A's template or signature
    assert client.get(f"/api/studio/templates/{tpl_id}", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/studio/templates/{tpl_id}", json={"name": "Hijack"}, headers=hdr_b).status_code == 404
    assert client.delete(f"/api/studio/templates/{tpl_id}", headers=hdr_b).status_code == 404
    assert client.patch(f"/api/studio/signatures/{sig_id}", json={"name": "Hijack"}, headers=hdr_b).status_code == 404
    assert client.delete(f"/api/studio/signatures/{sig_id}", headers=hdr_b).status_code == 404


def test_send_test_email_does_not_pollute_logs_and_snapshot_survives_delete(client, monkeypatch):
    hdr, uid = _create_tenant(client, "sender_u", "sender@sellgym.in")

    sent_calls = []

    def _fake_send_email(*args, **kwargs):
        sent_calls.append({"args": args, "kwargs": kwargs})
        return SendResult(message_id="<test-msg-1@sellgym.in>")

    monkeypatch.setattr("app.routers.studio.send_email", _fake_send_email)
    monkeypatch.setattr("app.sender.send_email", _fake_send_email)

    # Create inbox owned by user
    inbox_res = client.post(
        "/api/inboxes",
        json={
            "email": "outreach@sellgym.in",
            "display_name": "Alex Rivera",
            "provider": "smtp",
            "max_per_day": 50,
            "wait_minutes": 3,
            "smtp": {
                "smtp_host": "mail.example.com",
                "smtp_port": 587,
                "smtp_username": "outreach@sellgym.in",
                "smtp_password": "secret",
                "smtp_use_tls": True,
                "smtp_use_ssl": False,
            },
        },
        headers=hdr,
    )
    assert inbox_res.status_code in (200, 201), inbox_res.text
    inbox_id = inbox_res.json()["id"]

    # Create custom template & signature
    tpl_res = client.post(
        "/api/studio/templates",
        json={
            "name": "Custom Launch",
            "category": "professional",
            "subject_default": "Hello {{first_name}} at {{company_name}}",
            "design_json": {**SYSTEM_EMAIL_TEMPLATES[1]["design_json"], "headline": "Built for {{company_name}}"},
        },
        headers=hdr,
    )
    assert tpl_res.status_code == 201
    tpl_id = tpl_res.json()["id"]

    sig_res = client.post(
        "/api/studio/signatures",
        json={
            "name": "Alex Exec",
            "layout_key": "executive_business",
            "fields_json": {"full_name": "Alex Rivera", "job_title": "Founder", "company": "SellGym", "email": "outreach@sellgym.in"},
            "socials_json": {"linkedin": {"enabled": True, "url": "https://linkedin.com/in/alexrivera"}},
            "is_default": True,
        },
        headers=hdr,
    )
    assert sig_res.status_code == 201
    sig_id = sig_res.json()["id"]

    # Assign signature explicitly to inbox too
    assign_res = client.put(f"/api/studio/inboxes/{inbox_id}/signature", json={"signature_id": sig_id}, headers=hdr)
    assert assign_res.status_code == 200

    # Create campaign + sequence using custom template + signature
    camp_res = client.post("/api/campaigns", json={"name": "Studio Campaign", "inbox_ids": [inbox_id]}, headers=hdr)
    assert camp_res.status_code in (200, 201), camp_res.text
    cid = camp_res.json()["id"]

    seq_res = client.post(
        f"/api/campaigns/{cid}/sequences",
        json={
            "position": 0,
            "subject": "Idea for {{company_name}}",
            "body": "<p>Hi {{first_name}}, custom studio pitch body.</p>",
            "wait_days": 0,
            "is_html": True,
            "template_id": tpl_id,
            "signature_mode": "specific",
            "signature_id": sig_id,
        },
        headers=hdr,
    )
    assert seq_res.status_code in (200, 201), seq_res.text
    seq_id = seq_res.json()["id"]
    assert seq_res.json()["template_snapshot_json"] is not None
    assert seq_res.json()["signature_snapshot_json"] is not None

    # Standalone studio test email + campaign test email
    test1 = client.post(
        "/api/studio/send-test",
        json={
            "to_email": "qa@example.com",
            "inbox_id": inbox_id,
            "subject": "Studio test for {{company_name}}",
            "body_html": "<p>Testing {{first_name}}</p>",
            "template_id": tpl_id,
            "signature_mode": "specific",
            "signature_id": sig_id,
        },
        headers=hdr,
    )
    assert test1.status_code == 200, test1.text
    assert test1.json()["ok"] is True

    test2 = client.post(
        f"/api/campaigns/{cid}/send-test",
        json={
            "to_email": "qa@example.com",
            "inbox_id": inbox_id,
            "sequence_id": seq_id,
        },
        headers=hdr,
    )
    assert test2.status_code == 200, test2.text
    assert len(sent_calls) == 2
    for call in sent_calls:
        html_sent = call["kwargs"]["body"]
        assert html_sent.count(SIGNATURE_MARKER) == 1
        assert "Alex Rivera" in html_sent
        assert "{{" not in html_sent

    # Delete original custom template & signature — sequence snapshots keep working!
    assert client.delete(f"/api/studio/templates/{tpl_id}", headers=hdr).status_code == 200
    assert client.delete(f"/api/studio/signatures/{sig_id}", headers=hdr).status_code == 200

    prev_after_del = client.post(
        f"/api/campaigns/{cid}/preview",
        json={"sequence_id": seq_id, "inbox_id": inbox_id, "use_sample": True},
        headers=hdr,
    )
    assert prev_after_del.status_code == 200, prev_after_del.text
    assert "Alex Rivera" in prev_after_del.json()["body"]
    assert "Built for" in prev_after_del.json()["body"]

    # Confirm zero EmailLog / QueueSlot created by test sends
    camp_after = client.get(f"/api/campaigns/{cid}", headers=hdr)
    assert camp_after.status_code == 200
    assert (camp_after.json().get("stats") or {}).get("sent", 0) == 0
    queue_after = client.get(f"/api/campaigns/{cid}/queue", headers=hdr)
    assert queue_after.status_code == 200
    assert queue_after.json() == []


@pytest.mark.asyncio
async def test_render_campaign_step_content_no_signature_duplication_with_quote(session):
    inbox = Inbox(email="rep@sellgym.in", display_name="Alex Rep", provider="smtp", max_emails_per_day=50, wait_minutes_between=3)
    session.add(inbox)
    await session.flush()

    camp = Campaign(name="Multi-Step Studio", owner_id=1)
    session.add(camp)
    await session.flush()

    lead = Lead(
        email="sarah@northstar.io",
        name="Sarah Chen",
        custom_data={"first_name": "Sarah", "last_name": "Chen", "company": "Northstar", "title": "VP Ops"},
    )
    session.add(lead)
    await session.flush()

    cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
    session.add(cl)
    await session.flush()

    sig = EmailSignature(
        owner_id=1,
        name="Rep Sig",
        layout_key="profile_photo",
        fields_json={"full_name": "Alex Rep", "email": "rep@sellgym.in"},
        socials_json={},
        style_json={},
    )
    session.add(sig)
    await session.flush()

    seq1 = Sequence(
        campaign_id=camp.id,
        position=0,
        subject="Step 1 for {{company_name}}",
        body="<p>Hi {{first_name}}, initial note.</p>",
        is_html=True,
        template_snapshot_json=SYSTEM_EMAIL_TEMPLATES[0]["design_json"],
        signature_mode="specific",
        signature_id=sig.id,
        signature_snapshot_json={"layout_key": sig.layout_key, "fields_json": sig.fields_json, "socials_json": {}, "style_json": {}},
    )
    seq2 = Sequence(
        campaign_id=camp.id,
        position=1,
        subject="Re: Step 1 for {{company_name}}",
        body="<p>Quick bump {{first_name}}!</p>",
        is_html=True,
        template_snapshot_json=SYSTEM_EMAIL_TEMPLATES[4]["design_json"],
        signature_mode="specific",
        signature_id=sig.id,
        signature_snapshot_json={"layout_key": sig.layout_key, "fields_json": sig.fields_json, "socials_json": {}, "style_json": {}},
    )
    session.add_all([seq1, seq2])
    await session.flush()

    subj1, logged1, send1, _from1, _ld1 = await _render_campaign_step_content(
        session,
        campaign=camp,
        inbox=inbox,
        sequence=seq1,
        lead=lead,
        raw_subject=seq1.subject or "",
        raw_body=seq1.body or "",
        is_html=True,
        preview_text=None,
        unsub_url="https://app.sellgym.in/u/1",
        render_ctx=RenderContext(),
    )
    assert send1.count(SIGNATURE_MARKER) == 1
    assert "Sarah" in send1

    # Simulate follow-up step content and verify signature appears strictly ONCE (never duplicated)
    subj2, logged2, send2, _from2, _ld2 = await _render_campaign_step_content(
        session,
        campaign=camp,
        inbox=inbox,
        sequence=seq2,
        lead=lead,
        raw_subject=seq2.subject or "",
        raw_body=seq2.body or "",
        is_html=True,
        preview_text=None,
        unsub_url="https://app.sellgym.in/u/1",
        render_ctx=RenderContext(),
    )
    assert send2.count(SIGNATURE_MARKER) == 1
    assert "Quick bump Sarah!" in send2
