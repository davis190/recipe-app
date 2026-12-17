"""Render synthetic sources: web pages (with or without JSON-LD), cookbook photos, handwritten cards and video
frames. Deterministic (fixed seeds) so a case looks the same every run."""

from __future__ import annotations

import html as _html
import io
import json
import random
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HANDWRITING_FONTS = ["/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",   # macOS; elsewhere H* are pending
                     "/System/Library/Fonts/Noteworthy.ttc"]


def web_page(fx: dict, *, jsonld: bool) -> str:
    """A recipe blog page. With `jsonld`, the recipe(s) also go in a <script type="application/ld+json">."""
    parts = ['<!doctype html><html><head><meta charset="utf-8">']
    data = fx.get("jsonld")
    items = data if isinstance(data, list) else [data] if data else []
    title = items[0]["name"] if items else (fx.get("body") or "Recipe").splitlines()[0]
    parts.append(f"<title>{_html.escape(title)} | Example Kitchen</title>")
    if jsonld and items:
        graph = [{"@type": "Recipe", **{k: v for k, v in it.items()},
                  "recipeInstructions": [{"@type": "HowToStep", "text": s} for s in it.get("recipeInstructions", [])]}
                 for it in items]
        parts.append('<script type="application/ld+json">'
                     + json.dumps({"@context": "https://schema.org", "@graph": graph}) + "</script>")
    parts.append("</head><body><nav>Home · Recipes · About · Shop</nav><main>")
    if fx.get("preamble"):
        parts += [f"<p>{_html.escape(p)}</p>" for p in fx["preamble"].split("\n")]
    if fx.get("body"):
        parts += [f"<p>{_html.escape(line)}</p>" for line in fx["body"].split("\n")]
    elif items:                                  # visible recipe card mirrors the structured data
        for it in items:
            parts.append(f"<h2>{_html.escape(it['name'])}</h2>")
            if it.get("recipeYield"):
                parts.append(f"<p>Yield: {_html.escape(str(it['recipeYield']))}</p>")
            parts.append("<ul>" + "".join(f"<li>{_html.escape(x)}</li>" for x in it["recipeIngredient"]) + "</ul>")
            parts.append("<ol>" + "".join(f"<li>{_html.escape(x)}</li>" for x in it["recipeInstructions"]) + "</ol>")
    if fx.get("footer"):
        parts += [f"<p>{_html.escape(line)}</p>" for line in fx["footer"].split("\n")]
    parts.append("</main><footer>© Example Kitchen · Privacy · Contact</footer></body></html>")
    return "\n".join(parts)


def _font(size: int, path: str | None = None):
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def handwriting_font() -> str | None:
    return next((p for p in HANDWRITING_FONTS if Path(p).exists()), None)


def _page(text: str, *, style: str, seed: int, font_path: str | None = None) -> bytes:
    rnd = random.Random(seed)
    w, h = (1200, 1600) if style != "card" else (1500, 1000)
    bg = {"book": (250, 246, 236), "tilted": (248, 244, 232), "card": (255, 253, 245), "faint": (238, 234, 226),
          "handwritten": (252, 250, 240)}[style]
    ink = (95, 92, 88) if style == "faint" else (35, 32, 30) if style != "handwritten" else (30, 45, 110)
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    if style == "card" or style == "handwritten":                    # ruled index card
        for y in range(170, h, 56):
            d.line([(40, y), (w - 40, y)], fill=(170, 200, 230), width=2)
        d.line([(110, 40), (110, h - 40)], fill=(230, 150, 150), width=2)
    body = _font(30 if style != "faint" else 24, font_path)
    head = _font(52 if style != "faint" else 40, font_path)
    x, y = (150 if style in ("card", "handwritten") else 110), 90
    lines = text.split("\n")
    width = 70 if style != "card" else 80
    for n, line in enumerate(lines):
        f = head if n == 0 else body
        for chunk in textwrap.wrap(line, width) or [""]:
            jitter = rnd.randint(-3, 3) if style == "handwritten" else 0
            d.text((x + jitter, y), chunk, font=f, fill=ink)
            y += (72 if n == 0 else 50) if style != "faint" else (58 if n == 0 else 40)
        if n == 0:
            y += 20
    if style == "book":                                              # page number and running head
        d.text((w // 2 - 20, h - 70), str(40 + seed % 200), font=_font(24), fill=(120, 115, 105))
        d.text((110, 40), "SOUPS, SIDES & SUPPERS", font=_font(20), fill=(140, 130, 120))
    if style == "tilted":
        im = im.rotate(rnd.uniform(3, 5), resample=Image.Resampling.BICUBIC, expand=True, fillcolor=(90, 80, 70))
    if style in ("tilted", "faint"):
        noise = Image.effect_noise(im.size, 18).convert("RGB")
        im = Image.blend(im, noise, 0.08).filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=82)
    return buf.getvalue()


def photos(fx: dict, seed: int) -> list[bytes]:
    style = fx.get("style", "book")
    return [_page(p, style=style, seed=seed + i) for i, p in enumerate(fx["pages"])]


def handwritten(fx: dict, seed: int) -> list[bytes] | None:
    font = handwriting_font()
    if not font:
        return None
    return [_page(p, style="handwritten", seed=seed + i, font_path=font) for i, p in enumerate(fx["pages"])]


def frame(text: str, seed: int) -> bytes:
    """A vertical video still: a kitchen-ish scene (shapes, no text) or big on-screen text over it."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (540, 960), (rnd.randint(60, 120), rnd.randint(50, 90), rnd.randint(40, 70)))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 620, 540, 960], fill=(150, 120, 90))                           # counter
    for _ in range(5):                                                             # bowls, produce
        cx, cy, r = rnd.randint(60, 480), rnd.randint(560, 860), rnd.randint(30, 90)
        d.ellipse([cx - r, cy - r // 2, cx + r, cy + r // 2],
                  fill=(rnd.randint(150, 255), rnd.randint(80, 230), rnd.randint(40, 200)))
    if text:
        f = _font(44)
        lines = textwrap.wrap(text, 18)
        top = 300 - 30 * len(lines)
        for i, line in enumerate(lines):
            box = d.textbbox((0, 0), line, font=f)
            tw = box[2] - box[0]
            yy = top + i * 62
            d.rectangle([(540 - tw) // 2 - 14, yy - 8, (540 + tw) // 2 + 14, yy + 56], fill=(255, 255, 255))
            d.text(((540 - tw) // 2, yy), line, font=f, fill=(20, 20, 20))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def truth_text(fx: dict) -> str:
    """Everything the source really says — what grading checks "stated" values against."""
    parts = [fx.get(k) or "" for k in ("text", "preamble", "body", "footer", "caption", "speech")]
    parts += list(fx.get("pages") or []) + list(fx.get("frames") or [])
    data = fx.get("jsonld")
    for it in data if isinstance(data, list) else [data] if data else []:
        parts += [it.get("name", ""), str(it.get("recipeYield", "")), *it.get("recipeIngredient", []),
                  *it.get("recipeInstructions", [])]
        for k in ("prepTime", "cookTime", "totalTime"):
            if it.get(k):
                parts.append(f"{k} {_iso_minutes(it[k])} minutes")
    return "\n".join(p for p in parts if p)


def _iso_minutes(v: str) -> int:
    import re

    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?", v)
    return (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else 0
