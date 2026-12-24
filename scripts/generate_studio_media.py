"""Generate lightweight, crisp visual assets (PNG + animated GIFs + @2x social icons)
for SellGym's Email Design Studio.

Run once to regenerate ``app/static_studio/media`` assets committed cleanly to git
so Render deploys serve durable HTTPS assets with zero ephemeral filesystem loss.
"""
from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = Path(__file__).resolve().parent.parent / "app" / "static_studio" / "media"
SOCIAL_DIR = OUT_DIR / "social"

NAVY = (6, 32, 86)
NAVY_DEEP = (4, 20, 56)
SAPPHIRE = (11, 47, 112)
LIME = (132, 245, 0)
EMERALD = (16, 185, 129)
SKY = (14, 165, 233)
CORAL = (249, 115, 22)
SLATE_LIGHT = (241, 245, 249)
SLATE_MID = (100, 116, 139)
WHITE = (255, 255, 255)


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _gradient_bg(w: int, h: int, c1: tuple[int, int, int], c2: tuple[int, int, int], horizontal: bool = True) -> Image.Image:
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        for x in range(w):
            t = (x / max(1, w - 1)) * 0.72 + (y / max(1, h - 1)) * 0.28 if horizontal else y / max(1, h - 1)
            px[x, y] = _lerp_color(c1, c2, t)
    return img


def build_hero_saas_product_card() -> None:
    w, h = 1120, 460
    img = _gradient_bg(w, h, NAVY_DEEP, SAPPHIRE)
    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle dot matrix accent
    for gx in range(40, w, 44):
        for gy in range(36, h, 44):
            draw.ellipse((gx - 2, gy - 2, gx + 2, gy + 2), fill=(255, 255, 255, 20))

    # Glowing orb accents
    draw.ellipse((780, -100, 1220, 340), fill=(132, 245, 0, 28))
    draw.ellipse((-80, 220, 280, 560), fill=(14, 165, 233, 35))

    # Floating UI mockup window
    draw.rounded_rectangle((70, 54, 1050, 408), radius=24, fill=(255, 255, 255, 252))
    draw.rounded_rectangle((70, 54, 1050, 114), radius=24, fill=(248, 250, 252, 255))
    draw.rectangle((70, 90, 1050, 114), fill=(248, 250, 252, 255))
    draw.line((70, 114, 1050, 114), fill=(226, 232, 240, 255), width=2)

    # Traffic lights + url pill
    for idx, col in enumerate(((244, 63, 94), (251, 191, 36), (16, 185, 129))):
        cx = 104 + idx * 20
        draw.ellipse((cx - 6, 78, cx + 6, 90), fill=col)
    draw.rounded_rectangle((190, 72, 540, 98), radius=12, fill=(226, 232, 240, 180))
    draw.text((208, 77), "app.sellgym.in  /  pipeline-velocity", fill=SLATE_MID, font=_font(14, True))

    # Left column KPIs inside mockup
    draw.text((110, 140), "ACTIVE SEQUENCE HEALTH", fill=SLATE_MID, font=_font(14, True))
    draw.text((110, 166), "54.8% Open  ·  7.2% Reply", fill=NAVY, font=_font(28, True))

    # Stat pills
    cards = [
        ("Primary Inbox", "98.4%", EMERALD),
        ("Auto-Stopped", "142 leads", SKY),
        ("Meetings Booked", "29 this wk", NAVY),
    ]
    for i, (lbl, val, acc) in enumerate(cards):
        x0 = 110 + i * 205
        draw.rounded_rectangle((x0, 224, x0 + 188, 306), radius=14, fill=(248, 250, 252, 255), outline=(226, 232, 240, 255), width=2)
        draw.rounded_rectangle((x0 + 16, 242, x0 + 24, 288), radius=4, fill=acc)
        draw.text((x0 + 36, 242), lbl, fill=SLATE_MID, font=_font(13, False))
        draw.text((x0 + 36, 264), val, fill=NAVY, font=_font(20, True))

    # Mini spark bars bottom left
    draw.rounded_rectangle((110, 326, 710, 382), radius=12, fill=(241, 245, 249, 255))
    draw.text((128, 344), "Human-paced send window active  ·  Jitter 45s-180s", fill=NAVY, font=_font(15, True))
    draw.rounded_rectangle((592, 338, 694, 370), radius=10, fill=LIME)
    draw.text((612, 345), "ON TRACK", fill=NAVY, font=_font(13, True))

    # Right mini velocity chart
    draw.rounded_rectangle((742, 140, 1012, 382), radius=16, fill=(6, 32, 86, 255))
    draw.text((764, 162), "Weekly Conversions", fill=(203, 213, 225, 255), font=_font(14, True))
    draw.text((764, 186), "+38% MoM", fill=LIME, font=_font(26, True))
    heights = [38, 56, 48, 72, 92, 114, 128]
    for idx, bh in enumerate(heights):
        bx = 766 + idx * 32
        col = LIME if idx >= 5 else (56, 189, 248, 220)
        draw.rounded_rectangle((bx, 356 - bh, bx + 20, 356), radius=6, fill=col)

    img.resize((560, 230), Image.Resampling.LANCZOS).save(OUT_DIR / "hero-saas-product-card.png", optimize=True)


def build_creative_illustration() -> None:
    w, h = 1120, 480
    img = _gradient_bg(w, h, (255, 247, 237), (239, 246, 255))
    draw = ImageDraw.Draw(img, "RGBA")

    # Sculptural overlapping geometric shapes
    draw.ellipse((680, -40, 1160, 440), fill=(254, 215, 170, 140))
    draw.ellipse((740, 90, 1080, 430), fill=(191, 219, 254, 180))
    draw.rounded_rectangle((620, 76, 1020, 396), radius=32, fill=(6, 32, 86, 255))

    # Crisp envelope + flight arc artwork inside right illustration panel
    pts = []
    for step in range(36):
        t = step / 35.0
        px = 655 + t * 305
        py = 310 - math.sin(t * math.pi) * 145 - t * 65
        pts.append((px, py))
    for idx in range(0, len(pts) - 1, 2):
        draw.line([pts[idx], pts[idx + 1]], fill=LIME, width=5)

    # Stylized isometric card / envelope
    draw.rounded_rectangle((700, 176, 940, 332), radius=18, fill=(255, 255, 255, 255))
    draw.polygon([(706, 182), (820, 266), (934, 182)], outline=NAVY, width=6)
    draw.line((706, 324, 782, 246), fill=(148, 163, 184, 255), width=4)
    draw.line((934, 324, 858, 246), fill=(148, 163, 184, 255), width=4)
    draw.ellipse((894, 144, 954, 204), fill=LIME, outline=NAVY, width=5)
    draw.line((912, 174, 922, 185), fill=NAVY, width=5)
    draw.line((922, 185, 938, 164), fill=NAVY, width=5)

    # Left editorial badge & visual story anchor
    draw.rounded_rectangle((64, 78, 262, 114), radius=18, fill=NAVY)
    draw.text((84, 87), "CREATIVE DISPATCH", fill=LIME, font=_font(15, True))
    draw.text((64, 136), "Craft Outreach", fill=NAVY, font=_font(54, True))
    draw.text((64, 198), "People Remember.", fill=CORAL, font=_font(54, True))
    draw.text((64, 276), "Human storytelling, custom graphics,\nand zero spammy bloat.", fill=SLATE_MID, font=_font(24, False))

    # Mini pill strip
    draw.rounded_rectangle((64, 366, 224, 404), radius=12, fill=(255, 255, 255, 240), outline=(226, 232, 240, 255), width=2)
    draw.text((84, 376), "Curated Notes", fill=NAVY, font=_font(16, True))
    draw.rounded_rectangle((240, 366, 424, 404), radius=12, fill=(255, 255, 255, 240), outline=(226, 232, 240, 255), width=2)
    draw.text((260, 376), "High-Craft Layout", fill=NAVY, font=_font(16, True))

    img.resize((560, 240), Image.Resampling.LANCZOS).save(OUT_DIR / "illustration-creative-studio.png", optimize=True)


def build_gradient_abstract() -> None:
    w, h = 1120, 440
    img = _gradient_bg(w, h, (10, 25, 68), (22, 78, 152))
    draw = ImageDraw.Draw(img, "RGBA")

    # Abstract luminous ribbons and spheres
    draw.ellipse((-90, -110, 420, 390), fill=(14, 165, 233, 65))
    draw.ellipse((680, -80, 1220, 460), fill=(16, 185, 129, 65))
    draw.ellipse((820, 110, 1100, 390), fill=(132, 245, 0, 50))
    for i in range(6):
        y0 = 40 + i * 56
        draw.arc((-60, y0, 1180, y0 + 280), start=185, end=355, fill=(255, 255, 255, 24 + i * 6), width=3)

    # Glass badge + headline (readable first look)
    draw.rounded_rectangle((68, 72, 294, 110), radius=18, fill=(255, 255, 255, 26), outline=(132, 245, 0, 160), width=2)
    draw.text((90, 81), "NEXT-GEN WORKFLOWS", fill=LIME, font=_font(14, True))
    draw.text((68, 134), "Designed to Stand Out\nin Every Primary Inbox.", fill=WHITE, font=_font(48, True))
    draw.text((68, 262), "Architectural gradient composition with clean\nmobile-ready structure underneath.", fill=(203, 213, 225, 255), font=_font(22, False))

    # Crisp glass stat chips
    draw.rounded_rectangle((68, 342, 260, 390), radius=14, fill=(255, 255, 255, 24))
    draw.text((88, 356), "Table-Safe CSS", fill=WHITE, font=_font(16, True))
    draw.rounded_rectangle((276, 342, 488, 390), radius=14, fill=(255, 255, 255, 24))
    draw.text((298, 356), "Dark-Mode Tuned", fill=WHITE, font=_font(16, True))

    img.resize((560, 220), Image.Resampling.LANCZOS).save(OUT_DIR / "illustration-gradient-abstract.png", optimize=True)


def build_infographic_chart() -> None:
    w, h = 1120, 420
    img = _gradient_bg(w, h, (248, 250, 252), (241, 245, 249))
    draw = ImageDraw.Draw(img, "RGBA")

    draw.rounded_rectangle((24, 24, w - 24, h - 24), radius=26, fill=WHITE, outline=(226, 232, 240, 255), width=3)
    draw.text((60, 54), "OUTREACH BENCHMARK COMPARISON", fill=SAPPHIRE, font=_font(15, True))
    draw.text((60, 80), "Structured Sequences vs. One-Off Cold Blasts", fill=NAVY, font=_font(30, True))

    # Horizontal infographic comparison bars
    rows = [
        ("5-Step Personalized + Jitter", 0.86, "54% Open  |  7.4% Reply", NAVY, LIME),
        ("2-Step Basic Follow-Up", 0.54, "36% Open  |  3.1% Reply", (59, 130, 246), (147, 197, 253)),
        ("Single Unpaced Blast", 0.24, "19% Open  |  0.9% Reply", (148, 163, 184), (203, 213, 225)),
    ]
    for i, (label, frac, metric, bar_col, tip_col) in enumerate(rows):
        y = 148 + i * 82
        draw.text((60, y), label, fill=NAVY, font=_font(18, True))
        draw.text((760, y), metric, fill=SLATE_MID, font=_font(17, True))
        track_x0, track_x1 = 60, 1052
        draw.rounded_rectangle((track_x0, y + 32, track_x1, y + 58), radius=12, fill=(241, 245, 249, 255))
        fill_w = int((track_x1 - track_x0) * frac)
        draw.rounded_rectangle((track_x0, y + 32, track_x0 + fill_w, y + 58), radius=12, fill=bar_col)
        draw.ellipse((track_x0 + fill_w - 22, y + 34, track_x0 + fill_w - 4, y + 56), fill=tip_col)

    img.resize((560, 210), Image.Resampling.LANCZOS).save(OUT_DIR / "illustration-infographic-chart.png", optimize=True)


def build_animated_motion_hero() -> None:
    """12-frame smooth kinetic waveform + status pulse GIF.
    Frame 0 contains complete hero heading and readable message.
    """
    w, h = 580, 220
    frames: list[Image.Image] = []
    n_frames = 12
    for f in range(n_frames):
        phase = (f / n_frames) * 2 * math.pi
        img = _gradient_bg(w, h, NAVY_DEEP, (12, 52, 128))
        draw = ImageDraw.Draw(img, "RGBA")

        # Animated subtle glow ring + active live badge pulse
        pulse_r = 6 + 3 * math.sin(phase)
        draw.rounded_rectangle((28, 26, 178, 52), radius=13, fill=(255, 255, 255, 24))
        draw.ellipse((42 - pulse_r / 2, 39 - pulse_r / 2, 42 + pulse_r / 2, 39 + pulse_r / 2), fill=LIME)
        draw.text((54, 31), "LIVE PIPELINE SYNC", fill=LIME, font=_font(11, True))

        draw.text((28, 66), "Momentum That Lands\nin the Primary Inbox.", fill=WHITE, font=_font(26, True))
        draw.text((28, 136), "Timed follow-ups, instant reply stop,\nand verified brand delivery.", fill=(203, 213, 225, 255), font=_font(13, False))

        # Kinetic equalizer / trajectory bars on right
        for b in range(7):
            bx = 356 + b * 28
            bh = int(38 + 34 * (0.5 + 0.5 * math.sin(phase - b * 0.65)))
            col = LIME if b % 2 == 0 else SKY
            draw.rounded_rectangle((bx, 176 - bh, bx + 16, 176), radius=5, fill=col)

        # Moving progress highlight bar at bottom
        bar_x = int(28 + ((f / n_frames) * 180))
        draw.rounded_rectangle((28, 192, 552, 198), radius=3, fill=(255, 255, 255, 28))
        draw.rounded_rectangle((bar_x, 192, min(552, bar_x + 140), 198), radius=3, fill=LIME)

        frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))

    # Save crisp static Frame 0 fallback + optimized animated GIF
    frames[0].convert("RGB").save(OUT_DIR / "animated-motion-hero.png", optimize=True)
    frames[0].save(
        OUT_DIR / "animated-motion-hero.gif",
        save_all=True,
        append_images=frames[1:],
        duration=110,
        loop=0,
        optimize=True,
    )


def build_animated_event_banner() -> None:
    """10-frame subtle spotlight shimmer GIF for Event & Announcement."""
    w, h = 580, 210
    frames: list[Image.Image] = []
    n_frames = 10
    for f in range(n_frames):
        t = f / n_frames
        img = _gradient_bg(w, h, (15, 23, 42), (30, 58, 138))
        draw = ImageDraw.Draw(img, "RGBA")

        # Subtle moving spotlight arc inside banner (starts past frame 0 left edge cleanly)
        sx = int(120 + t * 480)
        draw.polygon([(sx, 0), (sx + 76, 0), (sx + 16, h), (sx - 60, h)], fill=(132, 245, 0, 18))

        # Concentric crest on right
        ring_alpha = int(45 + 35 * math.sin(t * 2 * math.pi))
        draw.ellipse((410, 32, 538, 160), outline=(132, 245, 0, ring_alpha + 80), width=3)
        draw.ellipse((430, 52, 518, 140), fill=(132, 245, 0, 36), outline=LIME, width=2)
        draw.text((454, 79), "VIP", fill=LIME, font=_font(24, True))

        draw.rounded_rectangle((28, 26, 192, 52), radius=13, fill=LIME)
        draw.text((42, 31), "EXECUTIVE INVITATION", fill=NAVY, font=_font(11, True))
        draw.text((28, 66), "Product Briefing &\nLive Q&A Session", fill=WHITE, font=_font(27, True))
        draw.text((28, 144), "Save your seat for an interactive walkthrough\nwith our engineering & growth leadership.", fill=(203, 213, 225, 255), font=_font(13, False))

        frames.append(img.convert("P", palette=Image.Palette.ADAPTIVE, colors=64))

    frames[0].convert("RGB").save(OUT_DIR / "animated-event-banner.png", optimize=True)
    frames[0].save(
        OUT_DIR / "animated-event-banner.gif",
        save_all=True,
        append_images=frames[1:],
        duration=130,
        loop=0,
        optimize=True,
    )


def build_social_icons() -> None:
    """Create crisp @2x (48x48) transparent PNG icons (white & dark ink) so emails
    can place them inside customizable colored <td> badges cleanly across Gmail/Outlook.
    """
    SOCIAL_DIR.mkdir(parents=True, exist_ok=True)
    size = 48

    def _draw_glyph(name: str, color: tuple[int, int, int, int]) -> Image.Image:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if name == "linkedin":
            d.text((11, 8), "in", fill=color, font=_font(28, True))
        elif name == "instagram":
            d.rounded_rectangle((10, 10, 38, 38), radius=9, outline=color, width=3)
            d.ellipse((17, 17, 31, 31), outline=color, width=3)
            d.ellipse((31, 13, 35, 17), fill=color)
        elif name == "facebook":
            d.text((16, 6), "f", fill=color, font=_font(32, True))
        elif name == "x":
            d.line((12, 12, 36, 36), fill=color, width=4)
            d.line((36, 12, 12, 36), fill=color, width=4)
        elif name == "youtube":
            d.rounded_rectangle((8, 13, 40, 35), radius=7, outline=color, width=3)
            d.polygon([(20, 18), (20, 30), (31, 24)], fill=color)
        elif name == "whatsapp":
            d.ellipse((10, 10, 38, 36), outline=color, width=3)
            d.polygon([(13, 32), (10, 40), (20, 35)], fill=color)
            d.arc((16, 16, 32, 30), start=15, end=210, fill=color, width=3)
        elif name in ("personal_website", "company_website"):
            d.ellipse((10, 10, 38, 38), outline=color, width=3)
            d.ellipse((17, 10, 31, 38), outline=color, width=2)
            d.line((10, 24, 38, 24), fill=color, width=2)
        else:
            # custom link chain
            d.rounded_rectangle((10, 18, 26, 30), radius=6, outline=color, width=3)
            d.rounded_rectangle((22, 18, 38, 30), radius=6, outline=color, width=3)
        return img

    names = [
        "linkedin",
        "instagram",
        "facebook",
        "x",
        "youtube",
        "whatsapp",
        "personal_website",
        "company_website",
        "custom",
    ]
    for n in names:
        _draw_glyph(n, (255, 255, 255, 255)).save(SOCIAL_DIR / f"{n}-white.png", optimize=True)
        _draw_glyph(n, (6, 32, 86, 255)).save(SOCIAL_DIR / f"{n}-dark.png", optimize=True)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    build_hero_saas_product_card()
    build_creative_illustration()
    build_gradient_abstract()
    build_infographic_chart()
    build_animated_motion_hero()
    build_animated_event_banner()
    build_social_icons()
    for p in sorted(OUT_DIR.rglob("*")):
        if p.is_file():
            print(f"{p.relative_to(OUT_DIR.parent.parent)}: {p.stat().st_size} bytes")


if __name__ == "__main__":
    main()
