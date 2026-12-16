"""The tabular recipe as a PNG for Slack (Slack can't draw the table). Same layout as the web (domain/table.py):
prep steps as full-width rows on top, ingredients down the left, steps spanning the rows they combine.

Drawn with Pillow's built-in font at 2× for sharp text on phones. Heights grow to fit wrapped text: a row is as
tall as its ingredient line, and a step whose text needs more room than its rows grows its last row.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

S = 2                              # pixel scale
LINE = 3 * S                       # grid line width
PAD = 9 * S
ING_W = 300 * S
STEP_W = 118 * S
GREEN = (47, 122, 77)
PAPER = (255, 253, 248)
PREP_BG = (236, 244, 238)
INK = (35, 38, 31)
MUTED = (108, 111, 100)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size * S)
    except TypeError:                  # very old Pillow without FreeType sizes
        return ImageFont.load_default()


FONT, SMALL = _font(15), _font(12)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for para in (text or "").split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines or [""]


def _h(lines: list[str], font) -> int:
    return len(lines) * (font.size + 5 * S)


def png(view: dict) -> bytes | None:
    """PNG bytes for a recipe view (domain/render.view), or None when it has no table."""
    t = view["table"]
    if not t["cells"]:
        return None
    ings = {i["id"]: i for i in view["ingredients"]}
    steps = {s["id"]: s for s in view["steps"]}
    ncols = t["ncols"]
    width = ING_W + (ncols - 1) * STEP_W + LINE * (ncols + 1)
    scratch = ImageDraw.Draw(Image.new("RGB", (10, 10)))

    def col_x(c: int) -> int:
        return LINE + (0 if c == 0 else ING_W + LINE + (c - 1) * (STEP_W + LINE))

    def col_w(c: int, span: int) -> int:
        if c == 0:
            return ING_W + (span - 1) * (STEP_W + LINE)
        return span * STEP_W + (span - 1) * LINE

    # text per cell
    prep_lines = []
    for sid in t["prep"]:
        s = steps[sid]
        label = s["action"] + "".join(f" · {x}" for x in (s.get("temp"), s.get("time")) if x)
        prep_lines.append(_wrap(scratch, label, FONT, width - 2 * PAD - 2 * LINE))
    cell_lines = {}
    for c in t["cells"]:
        w = col_w(c["col"], c["colspan"]) - 2 * PAD
        if c["kind"] == "ingredient":
            i = ings[c["id"]]
            text = " ".join(x for x in (i["amount"], i["item"]) if x) + (f", {i['note']}" if i.get("note") else "")
            cell_lines[id(c)] = (_wrap(scratch, text, FONT, w), [])
        elif c["kind"] == "step":
            s = steps[c["id"]]
            extra = " ".join(x for x in (s.get("temp"), s.get("time")) if x)
            cell_lines[id(c)] = (_wrap(scratch, s["action"], FONT, w), _wrap(scratch, extra, SMALL, w) if extra else [])

    nrows = len(t["rows"])
    row_h = [0] * nrows
    for c in t["cells"]:
        if c["kind"] == "ingredient":
            main, _ = cell_lines[id(c)]
            row_h[c["row"]] = max(row_h[c["row"]], _h(main, FONT) + 2 * PAD)
    row_h = [max(h, FONT.size + 2 * PAD + 5 * S) for h in row_h]
    for c in sorted((c for c in t["cells"] if c["kind"] == "step"), key=lambda c: c["rowspan"]):
        main, small = cell_lines[id(c)]
        need = _h(main, FONT) + (_h(small, SMALL) if small else 0) + 2 * PAD
        have = sum(row_h[c["row"]:c["row"] + c["rowspan"]]) + LINE * (c["rowspan"] - 1)
        if need > have:
            row_h[c["row"] + c["rowspan"] - 1] += need - have

    prep_h = [_h(lines, FONT) + 2 * PAD for lines in prep_lines]
    top = LINE + sum(h + LINE for h in prep_h)
    row_y = []
    y = top
    for h in row_h:
        row_y.append(y)
        y += h + LINE
    height = y

    img = Image.new("RGB", (width, height), GREEN)
    d = ImageDraw.Draw(img)

    y = LINE
    for lines, h in zip(prep_lines, prep_h, strict=True):
        d.rectangle([LINE, y, width - LINE - 1, y + h - 1], fill=PREP_BG)
        ty = y + PAD
        for ln in lines:
            d.text((width // 2, ty), ln, font=FONT, fill=INK, anchor="ma")
            ty += FONT.size + 5 * S
        y += h + LINE

    for c in t["cells"]:
        x, w = col_x(c["col"]), col_w(c["col"], c["colspan"])
        y0 = row_y[c["row"]]
        h = sum(row_h[c["row"]:c["row"] + c["rowspan"]]) + LINE * (c["rowspan"] - 1)
        d.rectangle([x, y0, x + w - 1, y0 + h - 1], fill=PAPER)
        if c["kind"] == "filler":
            continue
        main, small = cell_lines[id(c)]
        if c["kind"] == "ingredient":
            ty = y0 + PAD
            for ln in main:
                d.text((x + PAD, ty), ln, font=FONT, fill=INK)
                ty += FONT.size + 5 * S
        else:
            block = _h(main, FONT) + (_h(small, SMALL) if small else 0)
            ty = y0 + (h - block) // 2
            for ln in main:
                d.text((x + w // 2, ty), ln, font=FONT, fill=INK, anchor="ma")
                ty += FONT.size + 5 * S
            for ln in small:
                d.text((x + w // 2, ty), ln, font=SMALL, fill=MUTED, anchor="ma")
                ty += SMALL.size + 5 * S

    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
