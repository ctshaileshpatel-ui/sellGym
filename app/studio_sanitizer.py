"""HTML sanitizer, URL validator, and image upload guard for Email Design Studio."""
from __future__ import annotations

import html
import io
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

from PIL import Image, ImageSequence

__all__ = [
    "sanitize_studio_html",
    "validate_safe_url",
    "validate_and_optimize_image",
    "sanitize_hex_color",
]

# Dangerous tags dropped completely WITH their inner text/children
_DROP_WITH_CONTENT_TAGS = frozenset({
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "applet",
    "form",
    "input",
    "button",
    "textarea",
    "select",
    "option",
    "meta",
    "link",
    "base",
    "svg",
    "math",
    "noscript",
    "template",
})

# Safe email-compatible HTML tags
_ALLOWED_TAGS = frozenset({
    "a", "abbr", "b", "blockquote", "br", "caption", "center", "code", "col",
    "colgroup", "div", "em", "font", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "i", "img", "li", "ol", "p", "pre", "s", "small", "span", "strike",
    "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "u", "ul",
})

_VOID_TAGS = frozenset({"br", "col", "hr", "img"})

_ALLOWED_GLOBAL_ATTRS = frozenset({
    "align", "bgcolor", "border", "cellpadding", "cellspacing", "class",
    "color", "colspan", "dir", "face", "height", "lang", "role", "rowspan",
    "size", "style", "title", "valign", "width",
})

_ALLOWED_TAG_ATTRS: dict[str, frozenset[str]] = {
    "a": frozenset({"href", "name", "rel", "target"}),
    "img": frozenset({"alt", "height", "src", "width"}),
    "td": frozenset({"background", "nowrap"}),
    "th": frozenset({"background", "nowrap", "scope"}),
    "table": frozenset({"background", "summary"}),
}

_URL_ATTRS = frozenset({"href", "src", "background"})

_DANGEROUS_STYLE_RE = re.compile(
    r"(?:expression\s*\(|javascript\s*:|vbscript\s*:|behavior\s*:|-moz-binding|@import)",
    re.IGNORECASE,
)

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_SAFE_TOKEN_URL_RE = re.compile(r"^\{\{\s*([a-zA-Z0-9_.]+)(?:\s*\|\s*(.+?))?\s*\}\}$")


def sanitize_hex_color(value: str | None, default: str = "#062056") -> str:
    """Return a clean #RRGGBB or #RGB hex string, falling back to *default*."""
    raw = (value or "").strip()
    if _HEX_COLOR_RE.match(raw):
        return raw.lower()
    return default


def validate_safe_url(url: str | None, *, allow_relative: bool = True) -> str:
    """Validate an outbound or asset URL.

    Allows ``http://``, ``https://``, optional relative ``/api/...`` asset paths,
    or pure personalization placeholders like ``{{website}}`` / ``{{unsubscribe_link}}``.
    Rejects ``javascript:``, ``vbscript:``, ``data:``, malformed schemes, etc.
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    tok_m = _SAFE_TOKEN_URL_RE.match(raw)
    if tok_m:
        fallback_part = tok_m.group(2)
        if fallback_part is None:
            return raw
        # Validate fallback URL recursively so javascript: cannot hide inside {{var | fallback}}
        validate_safe_url(fallback_part.strip(), allow_relative=allow_relative)
        return raw
    # Strip invisible control chars before inspecting scheme
    compact = re.sub(r"[\x00-\x20]+", "", raw)
    lower = compact.lower()
    for blocked in ("javascript:", "vbscript:", "data:", "file:"):
        if lower.startswith(blocked):
            raise ValueError(f"Unsupported URL scheme in {raw!r}")

    if raw.startswith("/"):
        if not allow_relative or raw.startswith("//"):
            raise ValueError("URL must begin with https:// or http://")
        return raw

    if lower.startswith(("mailto:", "tel:")):
        if len(raw) < 6 or any(ch in raw for ch in ("<", ">", '"', "'")):
            raise ValueError("Invalid contact URI")
        return raw

    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("URL must use https:// or http://")
    host = (parsed.hostname or "").strip()
    if not host or "." not in host and host != "localhost":
        raise ValueError("URL must contain a valid domain name")
    return raw


def _sanitize_style_attr(style_val: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f]+", "", style_val or "").strip()
    if not cleaned:
        return ""
    if _DANGEROUS_STYLE_RE.search(cleaned):
        # Drop only offending declarations
        safe_decls = []
        for decl in cleaned.split(";"):
            d = decl.strip()
            if d and not _DANGEROUS_STYLE_RE.search(d):
                safe_decls.append(d)
        cleaned = "; ".join(safe_decls)
    return cleaned.replace('"', "'")


def _is_safe_attr_url(attr_val: str) -> bool:
    raw = (attr_val or "").strip()
    if not raw:
        return False
    if raw.startswith("#") or _SAFE_TOKEN_URL_RE.match(raw):
        return True
    try:
        validate_safe_url(raw, allow_relative=True)
        return True
    except ValueError:
        return False


class _EmailHTMLSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.out: list[str] = []
        self._drop_depth = 0
        self._drop_tag_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if t not in _VOID_TAGS:
                self._drop_depth += 1
                self._drop_tag_stack.append(t)
            return
        if t in _DROP_WITH_CONTENT_TAGS:
            if t not in _VOID_TAGS:
                self._drop_depth = 1
                self._drop_tag_stack.append(t)
            return
        if t not in _ALLOWED_TAGS:
            return

        tag_specific = _ALLOWED_TAG_ATTRS.get(t, frozenset())
        kept_attrs: list[str] = []
        has_href = False
        has_target_blank = False
        for k, v in attrs:
            ak = (k or "").strip().lower()
            if not ak or ak.startswith("on") or ak in ("srcdoc", "formaction"):
                continue
            if ak.startswith("data-") and re.match(r"^data-[a-z0-9_-]{1,32}$", ak):
                val = (v or "").replace('"', "'")
                kept_attrs.append(f'{ak}="{html.escape(val, quote=True)}"')
                continue
            if ak not in _ALLOWED_GLOBAL_ATTRS and ak not in tag_specific:
                continue
            val = "" if v is None else str(v)
            if ak in _URL_ATTRS:
                if not _is_safe_attr_url(val):
                    continue
                if ak == "href":
                    has_href = True
            elif ak == "style":
                val = _sanitize_style_attr(val)
                if not val:
                    continue
            elif ak == "target":
                if val.lower() == "_blank":
                    has_target_blank = True
                else:
                    val = "_blank"
                    has_target_blank = True
            kept_attrs.append(f'{ak}="{html.escape(val, quote=True)}"')

        if t == "a" and has_href and has_target_blank:
            if not any(a.startswith('rel="') for a in kept_attrs):
                kept_attrs.append('rel="noopener noreferrer"')

        attr_str = (" " + " ".join(kept_attrs)) if kept_attrs else ""
        if t in _VOID_TAGS:
            self.out.append(f"<{t}{attr_str} />")
        else:
            self.out.append(f"<{t}{attr_str}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._drop_depth > 0:
            if self._drop_tag_stack and self._drop_tag_stack[-1] == t:
                self._drop_tag_stack.pop()
                self._drop_depth -= 1
            elif t in _DROP_WITH_CONTENT_TAGS:
                self._drop_depth = max(0, self._drop_depth - 1)
            return
        if t in _ALLOWED_TAGS and t not in _VOID_TAGS:
            self.out.append(f"</{t}>")

    def handle_data(self, data: str) -> None:
        if self._drop_depth == 0:
            self.out.append(html.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth == 0:
            self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth == 0:
            self.out.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        # Strip HTML comments to avoid MSO conditional gadget abuse except safe mso markers?
        # Even safer: strip comments cleanly from user-provided fragments.
        return


def sanitize_studio_html(raw_html: str | None) -> str:
    """Sanitize user-authored HTML fragments against XSS while preserving safe email layout."""
    if not raw_html:
        return ""
    parser = _EmailHTMLSanitizer()
    parser.feed(raw_html)
    parser.close()
    return "".join(parser.out)


def validate_and_optimize_image(
    raw_bytes: bytes,
    filename: str = "asset.png",
    *,
    max_bytes: int = 750 * 1024,
    max_dim: int = 720,
) -> tuple[bytes, str, str]:
    """Verify image payload bytes via Pillow, strip EXIF, resize if oversized, and return
    ``(optimized_bytes, content_type, ext)``. Raises ``ValueError`` on invalid files.
    """
    if not raw_bytes:
        raise ValueError("Uploaded image is empty")
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Image exceeds maximum allowed size ({max_bytes // 1024} KB)")

    ext_hint = (filename or "").rsplit(".", 1)[-1].lower()
    if ext_hint == "svg":
        raise ValueError("SVG uploads are disabled for email security; upload PNG, JPG, WebP, or GIF")

    try:
        probe = Image.open(io.BytesIO(raw_bytes))
        fmt = (probe.format or "").upper()
        probe.verify()
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted image file: {exc}") from exc

    if fmt not in ("PNG", "JPEG", "WEBP", "GIF"):
        raise ValueError("Supported image formats are PNG, JPG, WebP, and GIF")

    img = Image.open(io.BytesIO(raw_bytes))
    if fmt == "GIF" and getattr(img, "is_animated", False):
        frames = [f.copy() for f in ImageSequence.Iterator(img)]
        if not frames:
            raise ValueError("Empty GIF file")
        buf = io.BytesIO()
        durations = [f.info.get("duration", 100) for f in frames]
        if max(img.size) > max_dim:
            frames = [f.convert("RGBA") for f in frames]
            for f in frames:
                f.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            frames = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=128) for f in frames]
        frames[0].save(
            buf,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            optimize=True,
        )
        out = buf.getvalue()
        if len(out) > max_bytes:
            raise ValueError("Animated GIF remains too large after optimization")
        return out, "image/gif", "gif"

    # Non-animated image: re-encode cleanly without EXIF/metadata
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    if fmt == "JPEG":
        rgb = img.convert("RGB")
        rgb.save(buf, format="JPEG", quality=86, optimize=True)
        return buf.getvalue(), "image/jpeg", "jpg"
    if fmt == "WEBP":
        img.save(buf, format="WEBP", quality=86, method=4)
        return buf.getvalue(), "image/webp", "webp"

    rgba = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
    rgba.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), "image/png", "png"
