"""Recipe pictures, drawn with Pillow and the bundled Inter font (fonts/, SIL OFL):

- `table_png(view)`: the tabular recipe alone, for Slack (Slack can't draw the table).
- `render(view, source, fmt, ...)`: the whole recipe card people download or send — a PNG, or a PDF on Letter
  pages. Title, credit and source, servings and times, the photo, the table (or the ingredient list and method),
  and the notes.

The card is drawn only from the display view (domain/render.view) and the recipe's source credit, so it can't
carry ratings, people's names, feedback or preferences — the same content as a public share link (SPEC §3.3).

The table uses the web's layout (domain/table.py): prep steps as full-width rows on top, ingredients down the
left, steps spanning the rows they combine. Heights grow to fit wrapped text: a row is as tall as its ingredient
line, and a step whose text needs more room than its rows grows its last row. Drawn at 2× for sharp text on phones.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

S = 2                              # pixel scale
LINE = 3 * S                       # grid line width
PAD = 9 * S
ING_W = 300 * S
STEP_W = 118 * S
MARGIN = 28 * S                    # card margin
CARD_W = 720 * S                   # card width unless the table needs more
GAP = 14 * S
GREEN = (47, 122, 77)
PAPER = (255, 253, 248)
PREP_BG = (236, 244, 238)
INK = (35, 38, 31)
MUTED = (108, 111, 100)
RULE = (226, 222, 210)
FONTS = Path(__file__).parent / "fonts"
FORMATS = {"png": "image/png", "pdf": "application/pdf"}
MAX_PHOTO_PIXELS = 40_000_000      # refuse to decode anything bigger (decompression bombs)
MAX_PAGES = 12
MAX_BYTES = 4_300_000              # Lambda responses cap at 6 MB, and the file goes out base64


@cache
def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / ("Inter-SemiBold.ttf" if bold else "Inter-Regular.ttf")), size * S)


def _lh(f) -> int:
    return f.size + 5 * S


# Emoji and pictographs: Inter has none, and a box in their place looks broken.
_NO_GLYPH = re.compile("[\U0001f000-\U0001faff☀-➿️‍]")


def _clean(text: str | None) -> str:
    return _NO_GLYPH.sub("", text or "").strip()


def _wrap(text: str, f, width: int) -> list[str]:
    scratch = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    lines: list[str] = []
    for para in _clean(text).split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}".strip()
            if scratch.textlength(trial, font=f) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines or [""]


def _h(lines: list[str], f) -> int:
    return len(lines) * _lh(f)


@dataclass
class Block:
    """A piece of the card, drawn on its own. `breaks` are y offsets where a page may cut it."""
    img: Image.Image
    breaks: list[int]


# ── the table ───────────────────────────────────────────────────────────────

def _table(view: dict) -> Block | None:
    t = view["table"]
    if not t["cells"]:
        return None
    body, small = font(15), font(12)
    ings = {i["id"]: i for i in view["ingredients"]}
    steps = {s["id"]: s for s in view["steps"]}
    ncols = t["ncols"]
    width = ING_W + (ncols - 1) * STEP_W + LINE * (ncols + 1)

    def col_x(c: int) -> int:
        return LINE + (0 if c == 0 else ING_W + LINE + (c - 1) * (STEP_W + LINE))

    def col_w(c: int, span: int) -> int:
        if c == 0:
            return ING_W + (span - 1) * (STEP_W + LINE)
        return span * STEP_W + (span - 1) * LINE

    prep_lines = []
    for sid in t["prep"]:
        s = steps[sid]
        label = s["action"] + "".join(f" · {x}" for x in (s.get("temp"), s.get("time")) if x)
        prep_lines.append(_wrap(label, body, width - 2 * PAD - 2 * LINE))
    cell_lines = {}
    for c in t["cells"]:
        w = col_w(c["col"], c["colspan"]) - 2 * PAD
        if c["kind"] == "ingredient":
            i = ings[c["id"]]
            text = " ".join(x for x in (i["amount"], i["item"]) if x) + (f", {i['note']}" if i.get("note") else "")
            cell_lines[id(c)] = (_wrap(text, body, w), [])
        elif c["kind"] == "step":
            s = steps[c["id"]]
            extra = " ".join(x for x in (s.get("temp"), s.get("time")) if x)
            cell_lines[id(c)] = (_wrap(s["action"], body, w), _wrap(extra, small, w) if extra else [])

    nrows = len(t["rows"])
    row_h = [0] * nrows
    for c in t["cells"]:
        if c["kind"] == "ingredient":
            main, _ = cell_lines[id(c)]
            row_h[c["row"]] = max(row_h[c["row"]], _h(main, body) + 2 * PAD)
    row_h = [max(h, body.size + 2 * PAD + 5 * S) for h in row_h]
    for c in sorted((c for c in t["cells"] if c["kind"] == "step"), key=lambda c: c["rowspan"]):
        main, sm = cell_lines[id(c)]
        need = _h(main, body) + (_h(sm, small) if sm else 0) + 2 * PAD
        have = sum(row_h[c["row"]:c["row"] + c["rowspan"]]) + LINE * (c["rowspan"] - 1)
        if need > have:
            row_h[c["row"] + c["rowspan"] - 1] += need - have

    prep_h = [_h(lines, body) + 2 * PAD for lines in prep_lines]
    top = LINE + sum(h + LINE for h in prep_h)
    row_y = []
    y = top
    for h in row_h:
        row_y.append(y)
        y += h + LINE
    height = y

    img = Image.new("RGB", (width, height), GREEN)
    d = ImageDraw.Draw(img)
    breaks = []
    y = LINE
    for lines, h in zip(prep_lines, prep_h, strict=True):
        d.rectangle([LINE, y, width - LINE - 1, y + h - 1], fill=PREP_BG)
        ty = y + PAD
        for ln in lines:
            d.text((width // 2, ty), ln, font=body, fill=INK, anchor="ma")
            ty += _lh(body)
        y += h + LINE
        breaks.append(y)

    for c in t["cells"]:
        x, w = col_x(c["col"]), col_w(c["col"], c["colspan"])
        y0 = row_y[c["row"]]
        h = sum(row_h[c["row"]:c["row"] + c["rowspan"]]) + LINE * (c["rowspan"] - 1)
        d.rectangle([x, y0, x + w - 1, y0 + h - 1], fill=PAPER)
        if c["kind"] == "filler":
            continue
        main, sm = cell_lines[id(c)]
        if c["kind"] == "ingredient":
            ty = y0 + PAD
            for ln in main:
                d.text((x + PAD, ty), ln, font=body, fill=INK)
                ty += _lh(body)
        else:
            block = _h(main, body) + (_h(sm, small) if sm else 0)
            ty = y0 + (h - block) // 2
            for ln in main:
                d.text((x + w // 2, ty), ln, font=body, fill=INK, anchor="ma")
                ty += _lh(body)
            for ln in sm:
                d.text((x + w // 2, ty), ln, font=small, fill=MUTED, anchor="ma")
                ty += _lh(small)
    breaks += [ry + h + LINE for ry, h in zip(row_y, row_h, strict=True)][:-1]
    return Block(img, breaks)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def table_png(view: dict) -> bytes | None:
    """PNG bytes of a recipe view's table, or None when it has no table."""
    b = _table(view)
    return _png(b.img) if b else None


# ── the card ────────────────────────────────────────────────────────────────

class _Text:
    """Lines of text drawn top to bottom into one block, with a break after every line."""

    def __init__(self, width: int):
        self.width = width
        self.ops: list[tuple] = []          # (x, y, text, font, fill)
        self.y = 0
        self.breaks: list[int] = []

    def para(self, text: str, f, fill=INK, indent: int = 0, prefix: str = "", gap: int = 0, hang_as: str = "") -> None:
        """`hang_as` sets the prefix column's width (so "9." and "10." line up their text)."""
        measure = ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength
        hang = int(measure(hang_as or prefix, font=f)) if prefix else 0
        lines = _wrap(text, f, self.width - indent - hang)
        for n, ln in enumerate(lines):
            if n == 0 and prefix:
                self.ops.append((indent, self.y, prefix, f, MUTED))
            self.ops.append((indent + hang, self.y, ln, f, fill))
            self.y += _lh(f)
        self.y += gap
        self.breaks.append(self.y)

    def space(self, h: int) -> None:
        self.y += h

    def block(self) -> Block | None:
        if not self.ops:
            return None
        img = Image.new("RGB", (self.width, max(self.y, 1)), PAPER)
        d = ImageDraw.Draw(img)
        for x, y, text, f, fill in self.ops:
            d.text((x, y), text, font=f, fill=fill)
        return Block(img, [b for b in self.breaks if b < self.y])


def _photo(data: bytes | None, width: int) -> Block | None:
    if not data:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        if im.width * im.height > MAX_PHOTO_PIXELS:
            return None
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:                    # a photo that won't decode just isn't on the card
        return None
    h = min(int(width * 0.42), int(width * im.height / max(im.width, 1)))
    return Block(ImageOps.fit(im, (width, h), Image.Resampling.LANCZOS), [])


def _credit(source: dict) -> tuple[str, str | None]:
    creator = (source.get("creator") or {})
    who = creator.get("name") or creator.get("handle")
    site = source.get("site")
    line = " · ".join(x for x in (f"By {who}" if who else None, site) if x)
    return line, source.get("url")


def _footer(site_url: str) -> str:
    return f"Saved with Recipes · {re.sub(r'^https?://', '', site_url).rstrip('/')}"


def _blocks(view: dict, source: dict, photo: bytes | None, layout: str, width: int, footer: str | None) -> list[Block]:
    title, h2, body, small = font(30, True), font(18, True), font(15), font(13)
    out: list[Block] = []
    if p := _photo(photo, width):
        out.append(p)

    head = _Text(width)
    head.para(view["title"], title, gap=4 * S)
    credit, url = _credit(source)
    if credit:
        head.para(credit, small, MUTED)
    if url:
        head.para(url if len(url) <= 110 else url[:107] + "…", small, MUTED)
    facts = []
    sv = view["servings"]
    if sv.get("value") is not None:
        facts.append(f"Serves {sv['value']:g}")
    for k in ("prep", "cook", "total"):
        if (t := view["times"].get(k)) and t.get("text"):
            facts.append(f"{k.capitalize()} {t['text']}")
    if facts:
        head.space(4 * S)
        head.para("   ·   ".join(facts), body)
    if view.get("summary"):
        head.space(4 * S)
        head.para(view["summary"], body, MUTED)
    if view.get("equipment"):
        head.para("Equipment: " + ", ".join(view["equipment"]), small, MUTED)
    out.append(head.block())

    table = _table(view) if layout == "table" else None
    if table:
        out.append(table)
    else:
        ings = _Text(width)
        ings.para("Ingredients", h2, gap=2 * S)
        last_group = None
        for i in view["ingredients"]:
            if i.get("group") and i["group"] != last_group:
                ings.space(4 * S)
                ings.para(i["group"], font(15, True))
            last_group = i.get("group")
            text = " ".join(x for x in (i["amount"], i["item"]) if x) + (f", {i['note']}" if i.get("note") else "")
            ings.para(text, body, prefix="•  ", gap=2 * S)
        out.append(ings.block())
        method = _Text(width)
        method.para("Method", h2, gap=2 * S)
        lines = view["instructions"] or [s["detail"] for s in view["steps"]]
        widest = f"{'0' * len(str(len(lines)))}.  "
        for n, s in enumerate(lines, 1):
            method.para(s, body, prefix=f"{n}.", gap=5 * S, hang_as=widest)
        out.append(method.block())

    if view.get("notes"):
        notes = _Text(width)
        notes.para("Notes", h2, gap=2 * S)
        for n in view["notes"]:
            notes.para(n, body, prefix="•  ", gap=2 * S)
        out.append(notes.block())

    if footer:
        foot = _Text(width)
        foot.para(footer, small, MUTED)
        out.append(foot.block())
    return [b for b in out if b]


def _width(view: dict, layout: str) -> int:
    t = view["table"]
    if layout != "table" or not t["cells"]:
        return CARD_W
    table_w = ING_W + (t["ncols"] - 1) * STEP_W + LINE * (t["ncols"] + 1)
    return max(CARD_W, table_w + 2 * MARGIN)


def _layout(view: dict, layout: str | None) -> str:
    """What the page shows: the table when the recipe has one (and the viewer didn't pick the list)."""
    has_table = bool(view["table"]["cells"])
    if layout == "list" or not has_table:
        return "list"
    if layout == "table":
        return "table"
    return "table" if view["table"].get("prefer") == "table" else "list"


def _stack(blocks: list[Block], width: int) -> Image.Image:
    height = MARGIN + sum(b.img.height for b in blocks) + GAP * (len(blocks) - 1) + MARGIN
    img = Image.new("RGB", (width, height), PAPER)
    ImageDraw.Draw(img).rectangle([0, 0, width, 3 * S], fill=GREEN)
    y = MARGIN
    for b in blocks:
        img.paste(b.img, (MARGIN + (width - 2 * MARGIN - b.img.width) // 2, y))
        y += b.img.height + GAP
    return img


def _pages(blocks: list[Block], width: int, footer: str) -> list[Image.Image]:
    """Letter pages (8.5 × 11 in) at the card's width. A block that doesn't fit the rest of a page starts the
    next; one taller than a page is cut at its breaks (table rows, list lines)."""
    page_h = round(width * 11 / 8.5)
    room = page_h - 2 * MARGIN - _lh(font(11))
    pages: list[list[tuple[Image.Image, int]]] = [[]]
    y = 0

    def place(im: Image.Image) -> None:
        nonlocal y
        pages[-1].append((im, y))
        y += im.height + GAP

    def new_page() -> None:
        nonlocal y
        if pages[-1]:
            pages.append([])
        y = 0

    for b in blocks:
        h = b.img.height
        if h <= room - y:
            place(b.img)
            continue
        if h <= room:
            new_page()
            place(b.img)
            continue
        top = 0
        while top < h:
            left = room - y
            if h - top <= left:
                place(b.img.crop((0, top, b.img.width, h)))
                break
            cuts = [c for c in b.breaks if top < c <= top + left]
            if not cuts and y > 0:
                new_page()
                continue
            cut = cuts[-1] if cuts and cuts[-1] - top > left // 3 else top + left
            if cut - top < left // 3 and y > 0:
                new_page()
                continue
            place(b.img.crop((0, top, b.img.width, cut)))
            new_page()
            top = cut
        if len(pages) > MAX_PAGES:
            break

    out = []
    pages = [p for p in pages if p][:MAX_PAGES]
    for n, items in enumerate(pages, 1):
        page = Image.new("RGB", (width, page_h), PAPER)
        d = ImageDraw.Draw(page)
        d.rectangle([0, 0, width, 3 * S], fill=GREEN)
        for im, py in items:
            page.paste(im, (MARGIN + (width - 2 * MARGIN - im.width) // 2, MARGIN + py))
        d.text((MARGIN, page_h - MARGIN // 2), footer, font=font(11), fill=MUTED, anchor="lb")
        if len(pages) > 1:
            d.text((width - MARGIN, page_h - MARGIN // 2), f"{n} / {len(pages)}", font=font(11), fill=MUTED,
                   anchor="rb")
        out.append(page)
    return out


def render(view: dict, source: dict, fmt: str = "png", *, photo: bytes | None = None, layout: str | None = None,
           site_url: str = "https://recipes.claytondavis.dev") -> bytes:
    """The recipe card as PNG or PDF bytes. `layout` is table | list (default: what the recipe prefers)."""
    if fmt not in FORMATS:
        raise ValueError(fmt)
    lay = _layout(view, layout)
    width = _width(view, lay)
    data = _render(view, source, fmt, photo, lay, width, _footer(site_url))
    if len(data) > MAX_BYTES and photo:              # too big to send: the photo is what goes
        data = _render(view, source, fmt, None, lay, width, _footer(site_url))
    return data


def _render(view: dict, source: dict, fmt: str, photo: bytes | None, lay: str, width: int, footer: str) -> bytes:
    if fmt == "png":
        return _png(_stack(_blocks(view, source, photo, lay, width - 2 * MARGIN, footer), width))
    pages = _pages(_blocks(view, source, photo, lay, width - 2 * MARGIN, None), width, footer)
    buf = io.BytesIO()
    pages[0].save(buf, "PDF", save_all=True, append_images=pages[1:], resolution=width / 8.5, quality=90,
                  title=_clean(view["title"]), producer="Recipes")
    return buf.getvalue()


def filename(title: str, fmt: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _clean(title).lower()).strip("-")[:60] or "recipe"
    return f"{slug}.{fmt}"
