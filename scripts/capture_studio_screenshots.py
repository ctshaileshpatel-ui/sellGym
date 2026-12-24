"""Automated Playwright + Chrome visual QA & 65+ Marketing Screenshot capture for SellGym Email Design Studio.

Uses ONLY synthetic demo data in a temporary SQLite database (no production data or secrets).
Outputs optimized WebP images (and animated GIF copies) to:
  marketing/public/marketing/email-studio/
"""
from __future__ import annotations

import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT_ROOT = ROOT / "marketing" / "public" / "marketing" / "email-studio"
TEMPLATES_DIR = OUT_ROOT / "templates"
SIGNATURES_DIR = OUT_ROOT / "signatures"
STUDIO_UI_DIR = OUT_ROOT / "studio-ui"
CAMPAIGN_DIR = OUT_ROOT / "campaign-integration"
ANIMATED_DIR = OUT_ROOT / "animated-previews"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_demo_avatar_png() -> bytes:
    img = Image.new("RGBA", (180, 180), (6, 32, 86, 255))
    d = ImageDraw.Draw(img)
    d.ellipse((14, 14, 166, 166), fill=(15, 76, 129, 255), outline=(132, 245, 0, 255), width=5)
    # Stylized clean vector avatar bust
    d.ellipse((62, 42, 118, 98), fill=(241, 245, 249, 255))
    d.chord((36, 102, 144, 174), 180, 360, fill=(226, 232, 240, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_demo_logo_png() -> bytes:
    img = Image.new("RGBA", (220, 64), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 8, 52, 56), radius=12, fill=(6, 32, 86, 255))
    d.ellipse((16, 20, 40, 44), fill=(132, 245, 0, 255))
    d.rounded_rectangle((64, 16, 150, 28), radius=4, fill=(6, 32, 86, 255))
    d.rounded_rectangle((64, 34, 124, 44), radius=4, fill=(100, 116, 139, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _save_webp(png_bytes: bytes, dest: Path, max_width: int = 1440) -> tuple[int, int, int]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    if im.width > max_width:
        ratio = max_width / float(im.width)
        im = im.resize((max_width, max(1, int(round(im.height * ratio)))), Image.Resampling.LANCZOS)
    im.save(dest, format="WEBP", quality=86, method=6)
    return im.width, im.height, dest.stat().st_size


def _api_call(base_url: str, path: str, method: str = "GET", payload: dict | None = None, token: str = "") -> dict:
    url = f"{base_url}{path}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _upload_png(base_url: str, path: str, png_bytes: bytes, filename: str, token: str) -> dict:
    boundary = "----SellGymQABoundary987654321"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + png_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _wait_iframe_ready(page, frame_selector: str, timeout_ms: int = 8000) -> None:
    page.wait_for_selector(frame_selector, timeout=timeout_ms)
    # Allow srcDoc layout + local images/GIFs inside iframe to paint cleanly
    page.wait_for_timeout(450)


def main() -> int:
    for d in (TEMPLATES_DIR, SIGNATURES_DIR, STUDIO_UI_DIR, CAMPAIGN_DIR, ANIMATED_DIR):
        d.mkdir(parents=True, exist_ok=True)

    tmp_dir = Path(tempfile.mkdtemp(prefix="sellgym_studio_qa_"))
    tmp_db = tmp_dir / "studio_qa.db"
    db_uri = f"sqlite+aiosqlite:///{tmp_db.as_posix()}"

    os.environ["DATABASE_URL"] = db_uri
    os.environ["TEST_DATABASE_URL"] = db_uri
    os.environ["QUICKLY_SETUP_CODE"] = "STUDIO-QA-2026"
    os.environ["QUICKLY_TEST_MODE"] = "0"
    os.environ["SELLGYM_INBOUND_WEBHOOK_SECRET"] = "qa-local-secret"
    os.environ["QUICKLY_PREBUILT_IMAGE"] = "0"

    import uvicorn
    from app import database as adb
    from app.main import app
    from app.routers import studio as studio_router
    from app.sender import SendResult
    from app import sender as sender_mod
    from app.studio_catalog import SOCIAL_PLATFORMS, SYSTEM_SIGNATURE_LAYOUTS

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    os.environ["BASE_URL"] = base_url

    # Safe mock email dispatch so UI Send Test button succeeds without external network traffic
    def _mock_send_email(*args, **kwargs):
        return SendResult(message_id="<studio-qa-test@sellgym.in>")

    studio_router.send_email = _mock_send_email
    sender_mod.send_email = _mock_send_email

    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    srv_thread = threading.Thread(target=server.run, daemon=True)
    srv_thread.start()

    # Wait for healthz
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/healthz", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)
    else:
        raise RuntimeError("Local QA server failed to become ready in time")

    captured_files: list[dict] = []
    console_errors: list[str] = []

    try:
        # 1. Seed synthetic demo user & workspace assets
        _api_call(
            base_url,
            "/api/auth/register",
            method="POST",
            payload={
                "username": "alexrivera",
                "email": "alex.rivera@sellgym.in",
                "password": "StudioQAPassword!9",
                "setup_code": "STUDIO-QA-2026",
            },
        )
        login_res = _api_call(
            base_url,
            "/api/auth/login",
            method="POST",
            payload={"username": "alexrivera", "password": "StudioQAPassword!9"},
        )
        token = login_res["access_token"]

        avatar_up = _upload_png(base_url, "/api/studio/assets", _make_demo_avatar_png(), "avatar.png", token)
        logo_up = _upload_png(base_url, "/api/studio/assets", _make_demo_logo_png(), "logo.png", token)

        inbox = _api_call(
            base_url,
            "/api/inboxes",
            method="POST",
            token=token,
            payload={
                "email": "alex@sellgym.in",
                "display_name": "Alex Rivera",
                "provider": "smtp",
                "max_per_day": 50,
                "wait_minutes": 3,
                "smtp": {
                    "smtp_host": "smtp.example.com",
                    "smtp_port": 587,
                    "smtp_username": "alex@sellgym.in",
                    "smtp_password": "demo-qa-password",
                    "smtp_use_tls": True,
                    "smtp_use_ssl": False,
                },
            },
        )
        inbox_id = inbox["id"]

        # Fetch all 10 system templates
        tpls = _api_call(base_url, "/api/studio/templates", token=token)["items"]
        assert len(tpls) == 10, f"Expected 10 templates, got {len(tpls)}"
        # Mark two templates as favorite & used so Studio UI filters look vivid
        _api_call(base_url, f"/api/studio/templates/{tpls[3]['id']}/favorite", method="POST", payload={"is_favorite": True}, token=token)
        _api_call(base_url, f"/api/studio/templates/{tpls[6]['id']}/favorite", method="POST", payload={"is_favorite": True}, token=token)
        _api_call(base_url, f"/api/studio/templates/{tpls[3]['id']}/mark-used", method="POST", token=token)

        # Create all 10 distinct Signature templates for our user
        created_sigs: list[dict] = []
        sample_socials = {
            "linkedin": {"enabled": True, "url": "https://linkedin.com/in/alexrivera"},
            "x": {"enabled": True, "url": "https://x.com/sellgym"},
            "instagram": {"enabled": True, "url": "https://instagram.com/sellgym"},
            "youtube": {"enabled": True, "url": "https://youtube.com/@sellgym"},
            "company_website": {"enabled": True, "url": "https://www.sellgym.in"},
            "custom_links": [{"label": "Book Demo", "url": "https://www.sellgym.in/demo", "enabled": True}],
        }
        for idx, spec in enumerate(SYSTEM_SIGNATURE_LAYOUTS):
            sig = _api_call(
                base_url,
                "/api/studio/signatures",
                method="POST",
                token=token,
                payload={
                    "name": spec["name"],
                    "layout_key": spec["layout_key"],
                    "is_default": idx == 3,  # Executive Business Card default
                    "fields_json": {
                        "full_name": "Alex Rivera",
                        "job_title": "VP of Growth",
                        "company": "SellGym",
                        "email": "alex@sellgym.in",
                        "phone": "+1 (415) 555-0148",
                        "website": "https://www.sellgym.in",
                        "location": "San Francisco, CA",
                        "description": "Sales is a discipline. Consistency builds pipeline.",
                        "custom_text": "SOC2-aligned outreach governance",
                        "cta_label": "Schedule 15-Min Walkthrough",
                        "cta_url": "https://www.sellgym.in/demo",
                        "photo_url": avatar_up["url"],
                        "logo_url": logo_up["url"],
                    },
                    "socials_json": sample_socials,
                    "style_json": {
                        "primary_color": "#062056",
                        "accent_color": "#84f500",
                        "text_color": "#334155",
                        "icon_style": "rounded_brand",
                        "icon_alignment": "left",
                    },
                },
            )
            created_sigs.append(sig)

        _api_call(
            base_url,
            f"/api/studio/inboxes/{inbox_id}/signature",
            method="PUT",
            token=token,
            payload={"signature_id": created_sigs[3]["id"]},
        )

        # Create synthetic demo Campaign with 2 Studio-powered steps & 1 synthetic lead
        camp = _api_call(
            base_url,
            "/api/campaigns",
            method="POST",
            token=token,
            payload={"name": "Q1 B2B Revenue Outreach", "inbox_ids": [inbox_id]},
        )
        cid = camp["id"]

        lead = _api_call(
            base_url,
            f"/api/campaigns/{cid}/leads",
            method="POST",
            token=token,
            payload=[{
                "email": "sarah.chen@northstarlogistics.io",
                "name": "Sarah Chen",
                "custom_data": {
                    "first_name": "Sarah",
                    "last_name": "Chen",
                    "company_name": "Northstar Logistics",
                    "job_title": "VP Revenue Operations",
                    "website": "https://northstarlogistics.io",
                },
            }],
        )

        _api_call(
            base_url,
            f"/api/campaigns/{cid}/sequences",
            method="POST",
            token=token,
            payload={
                "position": 0,
                "subject": "{{first_name}}, rapid pipeline ideas for {{company_name}}",
                "body": tpls[3]["design_json"]["body_html"],
                "preview_text": tpls[3]["preview_text"],
                "is_html": True,
                "wait_days_after_previous": 0,
                "template_id": tpls[3]["id"],
                "signature_mode": "specific",
                "signature_id": created_sigs[3]["id"],
            },
        )
        _api_call(
            base_url,
            f"/api/campaigns/{cid}/sequences",
            method="POST",
            token=token,
            payload={
                "position": 1,
                "subject": "Re: {{company_name}} Q1 workflow note",
                "body": tpls[4]["design_json"]["body_html"],
                "preview_text": "Quick human follow-up for {{first_name}}.",
                "is_html": True,
                "wait_days_after_previous": 3,
                "template_id": tpls[4]["id"],
                "signature_mode": "specific",
                "signature_id": created_sigs[1]["id"],
            },
        )

        # Clear stale template & animated captures cleanly before fresh run
        for folder in (TEMPLATES_DIR, ANIMATED_DIR):
            if folder.exists():
                for old_f in folder.iterdir():
                    if old_f.is_file():
                        old_f.unlink()
        ANIMATED_DIR.mkdir(parents=True, exist_ok=True)
        for gif_name in (
            "visual-split-editorial.gif",
            "visual-image-banner.gif",
            "visual-color-blocks.gif",
            "visual-creative-illustration.gif",
        ):
            src = ROOT / "app" / "static_studio" / "media" / gif_name
            if src.exists():
                dst = ANIMATED_DIR / gif_name
                shutil.copy2(src, dst)
                captured_files.append({"path": str(dst.relative_to(ROOT)), "kind": "gif", "bytes": dst.stat().st_size})

        # 2. Drive real local Chrome via Playwright for crisp full-app & standalone captures
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
            context.add_init_script("localStorage.setItem('onboardingCompleted', 'true');")
            page = context.new_page()

            def _on_console(msg):
                if msg.type == "error":
                    console_errors.append(msg.text)

            page.on("console", _on_console)
            page.on("pageerror", lambda err: console_errors.append(str(err)))

            # Log in cleanly through React SPA
            page.goto(f"{base_url}/login", wait_until="networkidle")
            page.fill("#login-username", "alex.rivera@sellgym.in")
            page.fill("#login-password", "StudioQAPassword!9")
            page.click('button[type="submit"]')
            page.wait_for_url(lambda u: "/login" not in u, timeout=15000)

            # Navigate to Email Studio (Templates Tab)
            page.goto(f"{base_url}/studio", wait_until="networkidle")
            page.wait_for_selector("h1:has-text('Craft Memorable Emails')", timeout=15000)
            page.wait_for_timeout(900)

            # Studio UI 1: Main Templates Gallery
            w, h, b = _save_webp(page.screenshot(full_page=False), STUDIO_UI_DIR / "templates-gallery.webp")
            captured_files.append({"path": "studio-ui/templates-gallery.webp", "w": w, "h": h, "bytes": b})

            # Studio UI 2: Visual & Creative filter
            page.click("button:has-text('Visual & Creative')")
            page.wait_for_timeout(450)
            w, h, b = _save_webp(page.screenshot(full_page=False), STUDIO_UI_DIR / "templates-category-creative.webp")
            captured_files.append({"path": "studio-ui/templates-category-creative.webp", "w": w, "h": h, "bytes": b})
            page.click("button:has-text('All Designs')")
            page.wait_for_timeout(450)

            # Dedicated isolated context for rendering standalone complete email & signature HTML cleanly
            render_page = browser.new_page(viewport={"width": 780, "height": 900}, device_scale_factor=1)
            mobile_page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=1)

            # Helper to capture all 4 views for each of the 10 Email Templates
            for idx, tpl in enumerate(tpls):
                slug = tpl["slug"]
                # Fetch rendered complete HTML via /api/studio/preview (template + default sig + sample lead)
                prev = _api_call(
                    base_url,
                    "/api/studio/preview",
                    method="POST",
                    token=token,
                    payload={
                        "subject": tpl["subject_default"],
                        "body_html": tpl["design_json"].get("body_html", ""),
                        "is_html": True,
                        "preview_text": tpl["preview_text"],
                        "template_id": tpl["id"],
                        "signature_mode": "default",
                        "inbox_id": inbox_id,
                    },
                )
                doc_html = (
                    "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                    "<meta name='viewport' content='width=device-width,initial-scale=1'/>"
                    "<style>html,body{margin:0;padding:18px;background:#f1f5f9;}img{max-width:100%;height:auto;}</style>"
                    f"</head><body>{prev['html_body']}</body></html>"
                )

                # View 1: Complete standalone Email Render
                render_page.set_content(doc_html, wait_until="networkidle")
                render_page.wait_for_timeout(350)
                w, h, b = _save_webp(render_page.screenshot(full_page=True), TEMPLATES_DIR / f"{slug}-email.webp", max_width=780)
                captured_files.append({"path": f"templates/{slug}-email.webp", "w": w, "h": h, "bytes": b})

                # View 2: Standalone Mobile 390x844 Render (+ assert zero horizontal overflow)
                mobile_page.set_content(doc_html, wait_until="networkidle")
                mobile_page.wait_for_timeout(300)
                overflow = mobile_page.evaluate(
                    "() => document.documentElement.scrollWidth - window.innerWidth"
                )
                if overflow > 4:
                    console_errors.append(f"Mobile horizontal overflow ({overflow}px) on template {slug}")
                w, h, b = _save_webp(mobile_page.screenshot(full_page=False), TEMPLATES_DIR / f"{slug}-mobile.webp", max_width=440)
                captured_files.append({"path": f"templates/{slug}-mobile.webp", "w": w, "h": h, "bytes": b})

                # View 3: App Preview Modal Desktop (1440x1000) via UI click on card idx
                preview_btns = page.locator("button:has-text('Preview & Test')")
                preview_btns.nth(idx).click()
                _wait_iframe_ready(page, 'iframe[title="SellGym Studio Email Preview"]')
                w, h, b = _save_webp(page.screenshot(full_page=False), TEMPLATES_DIR / f"{slug}-desktop.webp")
                captured_files.append({"path": f"templates/{slug}-desktop.webp", "w": w, "h": h, "bytes": b})
                page.click("button[aria-label='Close preview']")
                page.wait_for_timeout(200)

                # View 4: Inside SellGym Email Customizer Editor (1440x1000)
                edit_btns = page.locator("button:has-text('Customize')")
                edit_btns.nth(idx).click()
                page.wait_for_selector("text=Design Structure", timeout=8000)
                page.wait_for_timeout(350)
                if idx == 3:
                    # Capture studio-ui screenshot highlighting Variable Picker & Editor
                    w, h, b = _save_webp(page.screenshot(full_page=False), STUDIO_UI_DIR / "template-editor-variables.webp")
                    captured_files.append({"path": "studio-ui/template-editor-variables.webp", "w": w, "h": h, "bytes": b})
                w, h, b = _save_webp(page.screenshot(full_page=False), TEMPLATES_DIR / f"{slug}-editor.webp")
                captured_files.append({"path": f"templates/{slug}-editor.webp", "w": w, "h": h, "bytes": b})
                page.click("button:has-text('Cancel')")
                page.wait_for_timeout(200)

            # Switch to Signature Studio Tab
            page.evaluate("document.querySelector('main > div')?.scrollTo(0, 0); window.scrollTo(0, 0)")
            page.wait_for_timeout(200)
            page.click("button:has-text('Signatures (')")
            page.wait_for_selector("text=Your Branded Signatures", timeout=8000)
            page.wait_for_timeout(600)

            w, h, b = _save_webp(page.screenshot(full_page=False), STUDIO_UI_DIR / "signature-studio-gallery.webp")
            captured_files.append({"path": "studio-ui/signature-studio-gallery.webp", "w": w, "h": h, "bytes": b})

            # Scroll to capture Social Icons Configurator + Live Preview
            page.evaluate("document.querySelector('main > div')?.scrollTo(0, 720); window.scrollTo(0, 720)")
            page.wait_for_timeout(450)
            w, h, b = _save_webp(page.screenshot(full_page=False), STUDIO_UI_DIR / "signature-social-builder.webp")
            captured_files.append({"path": "studio-ui/signature-social-builder.webp", "w": w, "h": h, "bytes": b})
            page.evaluate("document.querySelector('main > div')?.scrollTo(0, 0); window.scrollTo(0, 0)")
            page.wait_for_timeout(300)

            # Capture all 10 Signature Designs (Preview + Editor)
            sig_render_page = browser.new_page(viewport={"width": 640, "height": 420}, device_scale_factor=1)
            for idx, sig in enumerate(created_sigs):
                lkey = sig["layout_key"]
                sig_doc = (
                    "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                    "<style>html,body{margin:0;padding:24px;background:#ffffff;font-family:Arial,sans-serif;}</style>"
                    f"</head><body>{sig['rendered_html']}</body></html>"
                )
                sig_render_page.set_content(sig_doc, wait_until="networkidle")
                sig_render_page.wait_for_timeout(300)
                w, h, b = _save_webp(sig_render_page.screenshot(full_page=True), SIGNATURES_DIR / f"{lkey}-preview.webp", max_width=640)
                captured_files.append({"path": f"signatures/{lkey}-preview.webp", "w": w, "h": h, "bytes": b})

                # Select layout in Signature Builder UI & capture Editor + Live Preview side-by-side
                edit_sig_btns = page.locator("button:has-text('Edit Design')")
                edit_sig_btns.nth(idx).click()
                page.wait_for_timeout(450)
                page.evaluate("document.querySelector('main > div')?.scrollTo(0, 420); window.scrollTo(0, 420)")
                page.wait_for_timeout(400)
                w, h, b = _save_webp(page.screenshot(full_page=False), SIGNATURES_DIR / f"{lkey}-editor.webp")
                captured_files.append({"path": f"signatures/{lkey}-editor.webp", "w": w, "h": h, "bytes": b})
                page.evaluate("document.querySelector('main > div')?.scrollTo(0, 0); window.scrollTo(0, 0)")
                page.wait_for_timeout(200)

            # 3. Campaign Composer Integration Screenshots
            page.goto(f"{base_url}/campaigns/{cid}#sequences", wait_until="networkidle")
            page.wait_for_selector("text=Q1 B2B Revenue Outreach", timeout=10000)
            page.wait_for_timeout(600)

            # Edit Step 1 (Shows Template & Signature selector)
            page.locator("button:text-is('Edit')").first.click()
            page.wait_for_selector("text=SellGym Design & Signature Studio", timeout=8000)
            page.wait_for_timeout(450)
            w, h, b = _save_webp(page.screenshot(full_page=False), CAMPAIGN_DIR / "campaign-step-studio-controls.webp")
            captured_files.append({"path": "campaign-integration/campaign-step-studio-controls.webp", "w": w, "h": h, "bytes": b})

            # Expand Customize Design inside Campaign Step
            page.click("button:has-text('Customize Design')")
            page.wait_for_timeout(450)
            w, h, b = _save_webp(page.screenshot(full_page=False), CAMPAIGN_DIR / "campaign-step-visual-customizer.webp")
            captured_files.append({"path": "campaign-integration/campaign-step-visual-customizer.webp", "w": w, "h": h, "bytes": b})

            # Open Campaign Step Studio Preview Modal & Send Test Email
            page.click("button:has-text('Desktop / Mobile Preview')")
            _wait_iframe_ready(page, 'iframe[title="SellGym Studio Email Preview"]')
            w, h, b = _save_webp(page.screenshot(full_page=False), CAMPAIGN_DIR / "campaign-studio-preview-desktop.webp")
            captured_files.append({"path": "campaign-integration/campaign-studio-preview-desktop.webp", "w": w, "h": h, "bytes": b})

            page.fill("input[placeholder='recipient@yourdomain.com']", "qa-reviewer@sellgym.in")
            page.click("button:has-text('Send Test')")
            page.wait_for_selector("text=Test sent via", timeout=8000)
            page.wait_for_timeout(250)
            w, h, b = _save_webp(page.screenshot(full_page=False), CAMPAIGN_DIR / "campaign-test-email-confirmed.webp")
            captured_files.append({"path": "campaign-integration/campaign-test-email-confirmed.webp", "w": w, "h": h, "bytes": b})

            render_page.close()
            mobile_page.close()
            sig_render_page.close()
            context.close()
            browser.close()

    finally:
        server.should_exit = True
        srv_thread.join(timeout=5)
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass

    manifest = {
        "total_assets": len(captured_files),
        "console_errors": console_errors,
        "files": captured_files,
    }
    print(json.dumps(manifest, indent=2))
    if console_errors:
        print(f"WARNING: {len(console_errors)} console errors observed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
