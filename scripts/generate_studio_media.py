"""Generate lightweight, crisp, completely TEXT-FREE art-directed studio artwork
(PNG + animated GIFs with complete Frame-1 static fallbacks + @2x social icons)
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

# Universal curated editorial palettes (zero brand lock-in)
STONE_LIGHT = (246, 243, 238)
STONE_MID = (229, 222, 212)
SAGE_DARK = (31, 58, 52)
SAGE_MID = (74, 114, 102)
SAGE_SOFT = (182, 204, 195)
TERRACOTTA = (204, 107, 73)
AMBER_GOLD = (232, 179, 92)
INK_CHARCOAL = (24, 28, 36)
SLATE_BLUE = (48, 72, 112)
COBALT = (38, 89, 214)
COBALT_SOFT = (165, 196, 248)
CREAM = (252, 250, 246)
ROSE_CLAY = (218, 152, 134)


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


def _gradient_bg(w: int, h: int, c1: tuple[int, int, int], c2: tuple[int, int, int], angle: float = 0.28) -> Image.Image:
    img = Image.new("RGB", (w, h))
    px = img.load()
    wx = max(0.0, min(1.0, 1.0 - angle))
    wy = 1.0 - wx
    for y in range(h):
        yn = y / max(1, h - 1)
        for x in range(w):
            xn = x / max(1, w - 1)
            px[x, y] = _lerp_color(c1, c2, xn * wx + yn * wy)
    return img


def _save_truecolor_gif(
    rgb_frames: list[Image.Image],
    png_path: Path,
    gif_path: Path,
    *,
    duration: int = 135,
    colors: int = 128,
) -> None:
    """Save crisp Frame-0 PNG fallback and palette-locked GIF with exact true colors across all frames."""
    rgb_frames[0].save(png_path, optimize=True)
    w, h = rgb_frames[0].size
    strip = Image.new("RGB", (w, h * len(rgb_frames)))
    for idx, frame in enumerate(rgb_frames):
        strip.paste(frame, (0, idx * h))
    master_pal = strip.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal_frames = [
        frame.quantize(palette=master_pal, dither=Image.Dither.NONE)
        for frame in rgb_frames
    ]
    pal_frames[0].save(
        gif_path,
        save_all=True,
        append_images=pal_frames[1:],
        duration=duration,
        loop=0,
        optimize=False,
    )


def build_split_visual() -> None:
    """Template 03 (Split Visual): Clean architectural arch & botanical minimal art (PNG + subtle GIF)."""
    w, h = 520, 620
    frames: list[Image.Image] = []
    for i in range(14):
        t = i / 14.0
        shift_y = int(round(math.sin(t * 2 * math.pi) * 8))
        shift_x = int(round(math.cos(t * 2 * math.pi) * 6))

        base = _gradient_bg(w, h, (239, 234, 226), (221, 212, 198), angle=0.55).convert("RGBA")
        draw = ImageDraw.Draw(base, "RGBA")

        # Soft background sun halo
        draw.ellipse((240 + shift_x, 70 + shift_y, 470 + shift_x, 300 + shift_y), fill=(232, 179, 92, 190))

        # Architectural deep sage doorway arch
        draw.rounded_rectangle((78, 130, 382, 580), radius=152, fill=(31, 58, 52, 255))
        draw.rectangle((78, 340, 382, 580), fill=(31, 58, 52, 255))

        # Inner layered stone arch
        draw.rounded_rectangle((128, 200, 332, 580), radius=102, fill=(74, 114, 102, 255))
        draw.rectangle((128, 360, 332, 580), fill=(74, 114, 102, 255))

        # Foreground warm terracotta pedestal & floating sculptural sphere
        draw.rounded_rectangle((164, 388, 434, 548), radius=28, fill=(204, 107, 73, 255))
        draw.ellipse((238 - shift_x, 265 + shift_y, 342 - shift_x, 369 + shift_y), fill=(252, 250, 246, 245))

        # Minimalist curved horizon linework
        draw.arc((36, 410, 484, 710), start=195, end=345, fill=(24, 28, 36, 95), width=3)
        draw.ellipse((410, 485 - shift_y, 438, 513 - shift_y), fill=(31, 58, 52, 220))

        frames.append(base.convert("RGB"))

    _save_truecolor_gif(
        frames,
        OUT_DIR / "visual-split-editorial.png",
        OUT_DIR / "visual-split-editorial.gif",
        duration=140,
        colors=128,
    )


def build_image_banner() -> None:
    """Template 04 (Image Banner): Panoramic atmospheric studio horizon (PNG + subtle GIF, 0 text)."""
    w, h = 640, 260
    frames: list[Image.Image] = []
    for i in range(16):
        t = i / 16.0
        orb_dx = int(round(math.sin(t * 2 * math.pi) * 10))
        wave_dy = int(round(math.cos(t * 2 * math.pi) * 6))

        base = _gradient_bg(w, h, (25, 42, 74), (67, 104, 146), angle=0.65).convert("RGBA")
        draw = ImageDraw.Draw(base, "RGBA")

        # Soft celestial orb
        draw.ellipse((425 + orb_dx, 26, 545 + orb_dx, 146), fill=(248, 214, 152, 225))
        draw.ellipse((405 + orb_dx, 6, 565 + orb_dx, 166), fill=(248, 214, 152, 42))

        # Back undulating ridge
        poly1 = [(-20, h)]
        for x in range(-20, w + 40, 20):
            y = 148 + int(22 * math.sin(x * 0.011 + 0.5)) + wave_dy
            poly1.append((x, y))
        poly1.append((w + 20, h))
        draw.polygon(poly1, fill=(44, 77, 118, 255))

        # Mid sage-teal ridge
        poly2 = [(-20, h)]
        for x in range(-20, w + 40, 20):
            y = 178 + int(18 * math.cos(x * 0.014 + 1.1)) - wave_dy // 2
            poly2.append((x, y))
        poly2.append((w + 20, h))
        draw.polygon(poly2, fill=(58, 121, 128, 255))

        # Foreground warm sand dunes silhouette
        poly3 = [(-20, h)]
        for x in range(-20, w + 40, 20):
            y = 212 + int(14 * math.sin(x * 0.016 + 2.2))
            poly3.append((x, y))
        poly3.append((w + 20, h))
        draw.polygon(poly3, fill=(226, 189, 146, 255))

        frames.append(base.convert("RGB"))

    _save_truecolor_gif(
        frames,
        OUT_DIR / "visual-image-banner.png",
        OUT_DIR / "visual-image-banner.gif",
        duration=135,
        colors=128,
    )


def build_editorial_accent() -> None:
    """Template 05 (Editorial): Optional subtle architectural fine-line monochrome strip (0 text)."""
    w, h = 600, 170
    img = _gradient_bg(w, h, (248, 246, 241), (241, 237, 229), angle=0.2).convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")

    # Minimalist fine architectural study (zero copy)
    draw.rectangle((24, 24, 576, 146), outline=(28, 28, 30, 50), width=1)
    for x in range(44, 240, 26):
        draw.line((x, 24, x, 146), fill=(28, 28, 30, 30), width=1)
    draw.arc((250, 30, 410, 190), start=180, end=360, fill=(28, 28, 30, 190), width=2)
    draw.arc((285, 58, 375, 148), start=180, end=360, fill=(176, 98, 66, 210), width=2)
    draw.ellipse((448, 52, 514, 118), fill=(28, 28, 30, 220))
    draw.ellipse((474, 72, 540, 138), outline=(176, 98, 66, 230), width=2)

    img.convert("RGB").save(OUT_DIR / "visual-editorial-accent.png", optimize=True)


def build_modular_and_columns() -> None:
    """Template 06 (Modular Cards) & Template 07 (Dual Column): Balanced geometric thumbnails (0 text)."""
    # Modular tile (560x260)
    img = _gradient_bg(560, 260, (241, 245, 249), (226, 232, 240), angle=0.4).convert("RGBA")
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle((34, 34, 234, 226), radius=24, fill=(38, 89, 214, 235))
    d.ellipse((150, 48, 310, 208), fill=(16, 185, 129, 210))
    d.rounded_rectangle((340, 56, 522, 204), radius=22, fill=(255, 255, 255, 245))
    d.ellipse((386, 86, 476, 176), fill=(232, 179, 92, 230))
    img.convert("RGB").save(OUT_DIR / "visual-module-card.png", optimize=True)

    # Dual Column Left (480x300)
    left = _gradient_bg(480, 300, (238, 242, 255), (224, 231, 255), angle=0.5).convert("RGBA")
    dl = ImageDraw.Draw(left, "RGBA")
    dl.ellipse((80, 42, 250, 212), fill=(55, 92, 219, 235))
    dl.rounded_rectangle((196, 94, 404, 254), radius=26, fill=(255, 255, 255, 245))
    dl.ellipse((254, 126, 346, 218), fill=(14, 165, 233, 220))
    dl.line((68, 254, 412, 254), fill=(30, 41, 59, 60), width=3)
    left.convert("RGB").save(OUT_DIR / "visual-column-left.png", optimize=True)

    # Dual Column Right (480x300)
    right = _gradient_bg(480, 300, (254, 243, 235), (253, 230, 216), angle=0.5).convert("RGBA")
    dr = ImageDraw.Draw(right, "RGBA")
    dr.rounded_rectangle((76, 48, 280, 248), radius=26, fill=(204, 107, 73, 235))
    dr.ellipse((212, 66, 396, 250), fill=(31, 58, 52, 235))
    dr.ellipse((256, 110, 352, 206), fill=(252, 250, 246, 245))
    dr.line((68, 254, 412, 254), fill=(30, 41, 59, 60), width=3)
    right.convert("RGB").save(OUT_DIR / "visual-column-right.png", optimize=True)


def build_color_blocks_media() -> None:
    """Template 08 (Color Blocks): Expressive Bauhaus geometric composition (GIF + static Frame-0 PNG, 0 text)."""
    w, h = 600, 220
    frames: list[Image.Image] = []
    for i in range(14):
        t = i / 14.0
        bob = int(round(math.sin(t * 2 * math.pi) * 8))
        slide = int(round(math.cos(t * 2 * math.pi) * 10))

        img = Image.new("RGBA", (w, h), (249, 247, 242, 255))
        draw = ImageDraw.Draw(img, "RGBA")

        # Asymmetric modular grid blocks
        draw.rounded_rectangle((18, 18, 214, 202), radius=18, fill=(28, 78, 216, 255))
        draw.rounded_rectangle((228, 18, 416, 104), radius=16, fill=(234, 179, 8, 255))
        draw.rounded_rectangle((228, 118, 416, 202), radius=16, fill=(24, 28, 36, 255))
        draw.rounded_rectangle((430, 18, 582, 202), radius=18, fill=(217, 95, 67, 255))

        # Geometric accents inside blocks (animated smoothly, Frame 0 centered)
        draw.ellipse((56 + slide // 2, 54 + bob, 176 + slide // 2, 174 + bob), fill=(249, 247, 242, 245))
        draw.ellipse((86 + slide // 2, 84 + bob, 146 + slide // 2, 144 + bob), fill=(217, 95, 67, 255))

        draw.ellipse((298 + slide, 36, 346 + slide, 84), fill=(24, 28, 36, 245))
        draw.rounded_rectangle((260 - slide, 144, 384 - slide, 176), radius=16, fill=(249, 247, 242, 235))

        draw.pieslice((454, 48 - bob // 2, 558, 152 - bob // 2), start=270, end=90, fill=(254, 243, 199, 245))
        draw.ellipse((492, 142 + bob // 2, 526, 176 + bob // 2), fill=(28, 78, 216, 255))

        frames.append(img.convert("RGB"))

    _save_truecolor_gif(
        frames,
        OUT_DIR / "visual-color-blocks.png",
        OUT_DIR / "visual-color-blocks.gif",
        duration=130,
        colors=64,
    )


def build_creative_illustration_media() -> None:
    """Template 10 (Creative Illustration): Original layered studio abstract artwork (GIF + Frame-0 PNG, 0 text)."""
    w, h = 620, 320
    frames: list[Image.Image] = []
    for i in range(16):
        t = i / 16.0
        dy = int(round(math.sin(t * 2 * math.pi) * 7))
        dx = int(round(math.cos(t * 2 * math.pi) * 7))

        img = _gradient_bg(w, h, (251, 246, 239), (242, 232, 219), angle=0.45).convert("RGBA")
        draw = ImageDraw.Draw(img, "RGBA")

        # Soft botanical/paper-cut studio shapes in balanced diagonal rhythm
        draw.ellipse((48, 34, 272, 258), fill=(244, 196, 148, 210))
        draw.rounded_rectangle((310, 42, 566, 274), radius=116, fill=(38, 86, 82, 235))

        # Midground layered petal / wave forms
        draw.ellipse((150 + dx, 68 - dy, 356 + dx, 274 - dy), fill=(217, 102, 74, 230))
        draw.ellipse((238 - dx, 110 + dy, 386 - dx, 258 + dy), fill=(252, 249, 244, 245))

        # Foreground celestial accents & fine balance arc
        draw.ellipse((426 + dx // 2, 76 + dy, 514 + dx // 2, 164 + dy), fill=(238, 185, 86, 250))
        draw.arc((84, 30, 540, 298), start=190, end=340, fill=(28, 38, 46, 150), width=3)
        draw.ellipse((124, 188 - dy, 154, 218 - dy), fill=(38, 86, 82, 240))
        draw.ellipse((492 - dx, 214, 526 - dx, 248), fill=(217, 102, 74, 235))

        frames.append(img.convert("RGB"))

    _save_truecolor_gif(
        frames,
        OUT_DIR / "visual-creative-illustration.png",
        OUT_DIR / "visual-creative-illustration.gif",
        duration=135,
        colors=128,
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


def cleanup_legacy_media() -> None:
    """Remove legacy promotional artwork files that contained hardcoded marketing text."""
    for legacy_name in (
        "hero-saas-card.png",
        "creative-illustration.png",
        "gradient-abstract.png",
        "infographic-chart.png",
        "animated-motion-hero.png",
        "animated-motion-hero.gif",
        "animated-event-banner.png",
        "animated-event-banner.gif",
    ):
        p = OUT_DIR / legacy_name
        if p.exists():
            p.unlink()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cleanup_legacy_media()
    build_split_visual()
    build_image_banner()
    build_editorial_accent()
    build_modular_and_columns()
    build_color_blocks_media()
    build_creative_illustration_media()
    build_social_icons()
    for p in sorted(OUT_DIR.rglob("*")):
        if p.is_file():
            print(f"{p.relative_to(OUT_DIR.parent.parent)}: {p.stat().st_size} bytes")


if __name__ == "__main__":
    main()
