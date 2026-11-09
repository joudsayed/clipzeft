"""Caption and heading rendering with Pillow.

Homebrew's ffmpeg no longer ships libass/drawtext, so instead of subtitle
filters we draw every caption "state" (a page of words with one highlighted)
as a transparent PNG and let ffmpeg overlay the sequence. The same images feed
the in-browser preview, so what you see while editing is what gets exported.

All sizes in styles are in pixels on the final 1080x1920 frame. ``scale``
renders smaller copies (the preview uses 0.5).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config

W, H = 1080, 1920
CAPTION_MAX_WIDTH = 840          # keeps captions clear of the TikTok/Reels button rail on the right
EMOJI_FONT = "/System/Library/Fonts/Apple Color Emoji.ttc"

# id -> (file, variable-font weight or None, label)
FONTS = {
    "montserrat-black": ("Montserrat-Variable.ttf", 900, "Montserrat Black"),
    "montserrat-extrabold": ("Montserrat-Variable.ttf", 800, "Montserrat ExtraBold"),
    "poppins-black": ("Poppins-Black.ttf", None, "Poppins Black"),
    "poppins-extrabold": ("Poppins-ExtraBold.ttf", None, "Poppins ExtraBold"),
    "anton": ("Anton-Regular.ttf", None, "Anton"),
    "bebas-neue": ("BebasNeue-Regular.ttf", None, "Bebas Neue"),
    "archivo-black": ("ArchivoBlack-Regular.ttf", None, "Archivo Black"),
    "luckiest-guy": ("LuckiestGuy-Regular.ttf", None, "Luckiest Guy"),
    "bangers": ("Bangers-Regular.ttf", None, "Bangers"),
    "lilita-one": ("LilitaOne-Regular.ttf", None, "Lilita One"),
    "rubik-bold": ("Rubik-Variable.ttf", 700, "Rubik Bold"),
    "rubik-black": ("Rubik-Variable.ttf", 900, "Rubik Black"),
}


@lru_cache(maxsize=256)
def font(font_id: str, size: int) -> ImageFont.FreeTypeFont:
    file, weight, _ = FONTS.get(font_id) or FONTS["montserrat-black"]
    f = ImageFont.truetype(str(config.FONTS_DIR / file), max(8, int(size)))
    if weight:
        try:
            f.set_variation_by_axes([weight])
        except Exception:
            pass
    return f


@lru_cache(maxsize=1)
def _emoji_font():
    try:
        return ImageFont.truetype(EMOJI_FONT, 160)  # Apple's emoji font only has fixed bitmap sizes
    except OSError:
        return None


@lru_cache(maxsize=512)
def emoji_image(ch: str, size: int) -> Image.Image | None:
    f = _emoji_font()
    if f is None or size <= 0:
        return None
    im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((20, 20), ch, font=f, embedded_color=True)
    box = im.getbbox()
    if not box:
        return None
    im = im.crop(box)
    ratio = size / max(im.width, im.height)
    return im.resize((max(1, int(im.width * ratio)), max(1, int(im.height * ratio))), Image.LANCZOS)


_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿\U0001F1E6-\U0001F1FF]"
)
_IGNORABLE = re.compile("[‍️\U0001F3FB-\U0001F3FF]")


def split_runs(text: str) -> list[tuple[str, bool]]:
    """Split text into (chunk, is_emoji) runs. ZWJ/skin-tone parts are dropped."""
    text = _IGNORABLE.sub("", text)
    runs: list[tuple[str, bool]] = []
    for ch in text:
        is_e = bool(_EMOJI_RE.match(ch))
        if runs and runs[-1][1] == is_e and not is_e:
            runs[-1] = (runs[-1][0] + ch, False)
        else:
            runs.append((ch, is_e))
    return runs


def text_width(text: str, f: ImageFont.FreeTypeFont) -> float:
    total = 0.0
    for chunk, is_e in split_runs(text):
        total += f.size * 1.08 if is_e else f.getlength(chunk)
    return total


def draw_text(img: Image.Image, x: float, baseline: float, text: str, f: ImageFont.FreeTypeFont,
              fill, stroke: int = 0, stroke_fill=None):
    """Draw text (with emoji support) starting at x on the given baseline."""
    d = ImageDraw.Draw(img)
    for chunk, is_e in split_runs(text):
        if is_e:
            em = emoji_image(chunk, int(f.size * 0.98))
            if em is not None:
                img.alpha_composite(em, (int(x + f.size * 0.05), int(baseline - f.size * 0.86)))
            x += f.size * 1.08
        else:
            d.text((x, baseline), chunk, font=f, fill=fill, anchor="ls",
                   stroke_width=stroke, stroke_fill=stroke_fill)
            x += f.getlength(chunk)


def hex_rgba(color: str, alpha: float = 1.0):
    c = (color or "#FFFFFF").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    return (r, g, b, int(round(255 * max(0.0, min(1.0, alpha)))))


# ---------------------------------------------------------------------------
# Captions
# ---------------------------------------------------------------------------

_STRIP = re.compile(r"[.,;:\"“”…]")
_PROFANITY = re.compile(
    r"(?i)\b(motherf\w*|f+u+c+k\w*|bullsh\w*|sh+i+t\w*|bitch\w*|cunt\w*|dick\w*|pussy\w*|asshole\w*|"
    r"bastard\w*|nigg\w*|fag\w*|retard\w*|whore\w*|slut\w*)\b")


def censor(text: str) -> str:
    """'fucking' -> 'f*ck*ng': keeps swear words readable but brand-safe."""
    return _PROFANITY.sub(lambda m: m.group(0)[0] + re.sub(r"[aeiouAEIOU]", "*", m.group(0)[1:]), text)


def display_text(word: str, style: dict) -> str:
    t = censor(word) if style.get("censor") else word
    if style.get("strip_punctuation"):
        t = _STRIP.sub("", t)
    if style.get("uppercase"):
        t = t.upper()
    return t.strip() or word.strip()


@dataclass
class Page:
    words: list[dict]                 # each: text, start, end, emoji
    lines: list[list[int]] = field(default_factory=list)   # indices into words
    size: int = 80
    t0: float = 0.0
    t1: float = 0.0


def _wrap(widths: list[float], space: float, max_w: float) -> list[list[int]]:
    lines: list[list[int]] = [[]]
    cur = 0.0
    for i, w in enumerate(widths):
        add = w if not lines[-1] else space + w
        if lines[-1] and cur + add > max_w:
            lines.append([i])
            cur = w
        else:
            lines[-1].append(i)
            cur += add
    return lines


def paginate(words: list[dict], style: dict, clip_duration: float) -> list[Page]:
    """Group words into on-screen pages and work out line breaks (at full scale)."""
    size = int(style.get("size", 80))
    max_words = max(1, int(style.get("max_words", 3)))
    max_lines = max(1, int(style.get("max_lines", 2)))
    f = font(style.get("font", "montserrat-black"), size)
    space = f.getlength(" ")
    pages: list[Page] = []
    cur: list[dict] = []

    def fits(ws: list[dict]) -> bool:
        widths = [text_width(display_text(w["text"], style), f) for w in ws]
        return len(_wrap(widths, space, CAPTION_MAX_WIDTH)) <= max_lines

    for w in words:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            sentence_end = cur[-1]["text"].rstrip()[-1:] in ".?!"
            if len(cur) >= max_words or gap > 0.6 or sentence_end or not fits(cur + [w]):
                pages.append(Page(words=cur))
                cur = []
        cur.append(w)
    if cur:
        pages.append(Page(words=cur))

    for p in pages:
        p.size = size
        widths = [text_width(display_text(w["text"], style), f) for w in p.words]
        # A single very long word: shrink the font so it fits on one line.
        if len(p.words) == 1 and widths[0] > CAPTION_MAX_WIDTH:
            p.size = max(28, int(size * CAPTION_MAX_WIDTH / widths[0]))
            widths = [CAPTION_MAX_WIDTH]
        p.lines = _wrap(widths, space * p.size / size, CAPTION_MAX_WIDTH)
        p.t0 = p.words[0]["start"]
        p.t1 = p.words[-1]["end"]
    for a, b in zip(pages, pages[1:]):
        # Bridge short gaps so captions don't flicker between pages.
        a.t1 = b.t0 if b.t0 - a.t1 < 0.5 else a.t1 + 0.2
    if pages:
        pages[-1].t1 = min(clip_duration, pages[-1].t1 + 0.4)
    return pages


@dataclass
class Overlay:
    t0: float
    t1: float
    path: Path
    x: int
    y: int
    w: int
    h: int


class CaptionRenderer:
    """Renders caption states for one clip at a given scale."""

    def __init__(self, style: dict, scale: float = 1.0):
        self.style = style
        self.scale = scale
        self.base_size = int(style.get("size", 80))
        s = scale
        line_h = self.base_size * 1.12
        max_lines = max(1, int(style.get("max_lines", 2)))
        self.emoji_room = self.base_size * 1.6 if style.get("emoji") else 0
        self.margin = 40 + int(style.get("stroke_width", 0)) * 2
        block_h = line_h * max_lines
        band_h = block_h + self.emoji_room + self.margin * 2
        center_y = float(style.get("position", 0.68)) * H
        self.band_top = int(center_y - block_h / 2 - self.emoji_room - self.margin)
        self.band_top = max(0, min(H - int(band_h), self.band_top))
        self.full_band_h = int(band_h)
        self.block_center_y = center_y - self.band_top  # in full-scale band coords
        self.w = int(round(W * s))
        self.h = int(round(band_h * s))

    # Positions of every word for a page (scaled band coordinates).
    def _layout(self, page: Page):
        s = self.scale
        st = self.style
        f = font(st.get("font", "montserrat-black"), int(page.size * s))
        space = f.getlength(" ")
        line_h = page.size * 1.12 * s
        n = len(page.lines)
        top = self.block_center_y * s - n * line_h / 2
        boxes = []
        for li, line in enumerate(page.lines):
            texts = [display_text(page.words[i]["text"], st) for i in line]
            widths = [text_width(t, f) for t in texts]
            total = sum(widths) + space * (len(widths) - 1)
            x = self.w / 2 - total / 2
            baseline = top + li * line_h + page.size * s * 0.86
            for i, t, wd in zip(line, texts, widths):
                boxes.append((i, t, x, baseline, wd))
                x += wd + space
        return f, boxes, top, n * line_h

    def _shadow(self, f, boxes) -> Image.Image:
        s = self.scale
        sw = int(self.style.get("stroke_width", 0) * s)
        mask = Image.new("L", (self.w, self.h), 0)
        d = ImageDraw.Draw(mask)
        for _, t, x, baseline, _ in boxes:
            d.text((x, baseline + 6 * s), _IGNORABLE.sub("", _EMOJI_RE.sub("", t)), font=f, fill=150,
                   anchor="ls", stroke_width=sw, stroke_fill=150)
        mask = mask.filter(ImageFilter.GaussianBlur(max(1, 7 * s)))
        layer = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        layer.putalpha(mask)
        return layer

    def render_page(self, page: Page, active: int, emoji_words: list[int]) -> Image.Image:
        st = self.style
        s = self.scale
        f, boxes, top, block_h = self._layout(page)
        img = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        if st.get("shadow", True):
            img.alpha_composite(self._shadow(f, boxes))
        sw = int(st.get("stroke_width", 0) * s)
        stroke_fill = hex_rgba(st.get("stroke_color", "#000000"))
        mode = st.get("highlight", "color")
        d = ImageDraw.Draw(img)
        for i, t, x, baseline, wd in boxes:
            is_active = i == active
            fill = hex_rgba(st.get("color", "#FFFFFF"))
            stroke = sw
            if is_active and mode == "color":
                fill = hex_rgba(st.get("active_color", "#00F0B5"))
            if is_active and mode == "box":
                pad_x, pad_y = page.size * s * 0.16, page.size * s * 0.10
                asc = page.size * s * 0.80
                d.rounded_rectangle(
                    (x - pad_x, baseline - asc - pad_y, x + wd + pad_x, baseline + page.size * s * 0.12 + pad_y),
                    radius=int(page.size * s * 0.22), fill=hex_rgba(st.get("box_color", "#00F0B5")),
                )
                fill = hex_rgba(st.get("box_text_color", "#160F33"))
                stroke = 0
            draw_text(img, x, baseline, t, f, fill, stroke, stroke_fill)
        # Emoji hits float above the caption block.
        if emoji_words:
            em_size = int(page.size * s * 1.35)
            n = len(emoji_words)
            gap = em_size * 0.15
            total = n * em_size + (n - 1) * gap
            x = self.w / 2 - total / 2
            for wi in emoji_words:
                em = emoji_image(page.words[wi]["emoji"], em_size)
                if em is not None:
                    img.alpha_composite(em, (int(x), int(max(0, top - em_size - 10 * s))))
                x += em_size + gap
        return img

    def states(self, pages: list[Page]):
        """Yield (t0, t1, page, active_word, emoji_word_indices, is_page_start)."""
        for p in pages:
            for k, w in enumerate(p.words):
                t0 = p.t0 if k == 0 else w["start"]
                t1 = p.t1 if k == len(p.words) - 1 else p.words[k + 1]["start"]
                if t1 - t0 <= 0.001:
                    continue
                emo = [j for j, ww in enumerate(p.words)
                       if ww.get("emoji") and ww["start"] <= t0 + 0.01 and t0 < ww["start"] + 1.5 and j <= k]
                yield t0, t1, p, k, emo, k == 0


def pop_frames(img: Image.Image, center_y: float, steps=(0.80, 0.93)) -> list[Image.Image]:
    """Scaled-down copies for the page-entry pop (ease-out, no overshoot)."""
    out = []
    for sc in steps:
        w, h = max(1, int(img.width * sc)), max(1, int(img.height * sc))
        small = img.resize((w, h), Image.BILINEAR)
        frame = Image.new("RGBA", img.size, (0, 0, 0, 0))
        frame.alpha_composite(small, (int((img.width - w) / 2), int(center_y - center_y * sc)))
        out.append(frame)
    return out


def render_caption_overlays(words: list[dict], style: dict, duration: float, out_dir: Path,
                            scale: float = 1.0, fps: float = 30.0, animate: bool = True) -> list[Overlay]:
    """Render every caption state to PNGs. Returns timed overlays (full-frame coords at `scale`)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    renderer = CaptionRenderer(style, scale)
    pages = paginate(words, style, duration)
    overlays: list[Overlay] = []
    frame = 1.0 / max(1.0, fps)
    n = 0
    y = int(round(renderer.band_top * scale))
    for t0, t1, page, k, emo, page_start in renderer.states(pages):
        img = renderer.render_page(page, k, emo)
        if animate and page_start and style.get("animation") == "pop" and t1 - t0 > 3 * frame:
            for pf in pop_frames(img, renderer.block_center_y * scale):
                p = out_dir / f"c{n:05d}.png"
                pf.save(p, compress_level=1)
                overlays.append(Overlay(t0, t0 + frame, p, 0, y, renderer.w, renderer.h))
                t0 += frame
                n += 1
        p = out_dir / f"c{n:05d}.png"
        img.save(p, compress_level=1)
        overlays.append(Overlay(t0, t1, p, 0, y, renderer.w, renderer.h))
        n += 1
    return overlays


# ---------------------------------------------------------------------------
# Heading
# ---------------------------------------------------------------------------

def _heading_tokens(text: str) -> list[tuple[str, bool]]:
    """'He hits the *1v4 clutch*' -> [(He,False),(hits,False),(the,False),(1v4,True),(clutch,True)]"""
    tokens: list[tuple[str, bool]] = []
    accent = False
    for part in re.split(r"(\*)", text or ""):
        if part == "*":
            accent = not accent
            continue
        for w in part.split():
            tokens.append((w, accent))
    return tokens


def render_heading(text: str, style: dict, scale: float = 1.0) -> tuple[Image.Image, int, int] | None:
    """Returns (image, x, y) in scaled full-frame coordinates, or None for an empty heading."""
    tokens = _heading_tokens(text.strip())
    if not tokens:
        return None
    s = scale
    upper = style.get("uppercase", False)
    tokens = [(t.upper() if upper else t, a) for t, a in tokens]
    pad = int(style.get("padding", 28))
    max_text_w = W * float(style.get("max_width", 0.8)) - 2 * pad
    size = int(style.get("size", 60))
    while True:  # shrink until it fits in 3 lines
        f = font(style.get("font", "montserrat-extrabold"), size)
        widths = [text_width(t, f) for t, _ in tokens]
        lines = _wrap(widths, f.getlength(" "), max_text_w)
        if len(lines) <= 3 or size <= 34:
            break
        size = int(size * 0.9)
    # Re-measure at render scale.
    f = font(style.get("font", "montserrat-extrabold"), int(size * s))
    space = f.getlength(" ")
    line_h = size * 1.2 * s
    sw = int(style.get("stroke_width", 0) * s)
    line_widths = []
    for line in lines:
        line_widths.append(sum(text_width(tokens[i][0], f) for i in line) + space * (len(line) - 1))
    box_w = max(line_widths) + 2 * pad * s
    box_h = len(lines) * line_h + 2 * pad * s - size * 0.12 * s
    margin = int(30 * s + sw * 2)
    img = Image.new("RGBA", (int(box_w + 2 * margin), int(box_h + 2 * margin)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if style.get("box", True):
        d.rounded_rectangle((margin, margin, margin + box_w, margin + box_h),
                            radius=int(style.get("radius", 20) * s),
                            fill=hex_rgba(style.get("box_color", "#160F33"), float(style.get("box_opacity", 1.0))))
    elif not sw:
        # No box and no stroke: add a soft shadow so it stays readable on bright footage.
        style = {**style, "stroke_width": 0}
    fill = hex_rgba(style.get("color", "#FFFFFF"))
    accent = hex_rgba(style.get("accent_color", "#00F0B5"))
    stroke_fill = hex_rgba(style.get("stroke_color", "#000000"))
    for li, line in enumerate(lines):
        x = margin + (box_w - line_widths[li]) / 2
        baseline = margin + pad * s + li * line_h + size * s * 0.86
        for i in line:
            t, is_acc = tokens[i]
            draw_text(img, x, baseline, t, f, accent if is_acc else fill, sw, stroke_fill)
            x += text_width(t, f) + space
    rot = float(style.get("rotate", 0) or 0)
    if rot:
        img = img.rotate(rot, resample=Image.BICUBIC, expand=True)
    x = int(W * s / 2 - img.width / 2)
    y = int(float(style.get("position", 0.12)) * H * s - margin)
    return img, x, max(0, y)


def style_hash(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:14]


def font_list() -> list[dict]:
    return [{"id": k, "label": v[2]} for k, v in FONTS.items()]
