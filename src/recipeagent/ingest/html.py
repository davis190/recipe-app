"""HTML → (schema.org Recipe JSON-LD, page metadata, readable text). Standard library only.

Recipe sites almost always embed a schema.org `Recipe` in JSON-LD; when they do, it is the primary source and
its fields count as *stated*. The visible text is kept too (notes, tips, the author's own wording).
"""

from __future__ import annotations

import json
from html.parser import HTMLParser

from recipeagent.domain import units

_SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "nav", "footer", "form", "button", "select"}
_BLOCK = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "header",
          "ul", "ol", "table", "blockquote", "figcaption", "dd", "dt"}


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ld: list[str] = []
        self.meta: dict[str, str] = {}
        self.title = ""
        self.parts: list[str] = []
        self._skip = 0
        self._in_ld = False
        self._in_title = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and "ld+json" in a.get("type", "").lower():
            self._in_ld, self._buf = True, []
            return
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"].strip()
            return
        if tag == "title":
            self._in_title = True
        if tag in _SKIP:
            self._skip += 1
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self.ld.append("".join(self._buf))
            self._in_ld = False
            return
        if tag == "title":
            self._in_title = False
        if tag in _SKIP and self._skip:
            self._skip -= 1
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_ld:
            self._buf.append(data)
        elif self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def _types(node: dict) -> set[str]:
    t = node.get("@type")
    return {x.lower() for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)}


def _find_recipes(node) -> list[dict]:
    out = []
    if isinstance(node, list):
        for x in node:
            out += _find_recipes(x)
    elif isinstance(node, dict):
        if "recipe" in _types(node):
            out.append(node)
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in node:
                out += _find_recipes(node[k])
    return out


def _text(v) -> str:
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, dict):
        return _text(v.get("name") or v.get("text") or "")
    if isinstance(v, list):
        return ", ".join(t for t in (_text(x) for x in v) if t)
    return ""


def _instructions(v) -> list[str]:
    out: list[str] = []
    if isinstance(v, str):
        out += [s.strip() for s in v.split("\n") if s.strip()]
    elif isinstance(v, list):
        for x in v:
            out += _instructions(x)
    elif isinstance(v, dict):
        if "howtosection" in _types(v):
            if name := _text(v.get("name")):
                out.append(f"[{name}]")
            out += _instructions(v.get("itemListElement") or [])
        else:
            if t := (v.get("text") or v.get("name") or "").strip():
                out.append(t)
    return out


def _image(v) -> str | None:
    if isinstance(v, str):
        return v
    if isinstance(v, list) and v:
        return _image(v[0])
    if isinstance(v, dict):
        return v.get("url") or v.get("contentUrl")
    return None


def recipe_from_jsonld(r: dict) -> dict:
    """The useful parts of a schema.org Recipe, as plain text-friendly fields."""
    return {
        "name": _text(r.get("name")),
        "description": _text(r.get("description")),
        "author": _text(r.get("author")),
        "yield": _text(r.get("recipeYield")),
        "ingredients": [_text(x) for x in (r.get("recipeIngredient") or r.get("ingredients") or []) if _text(x)],
        "instructions": _instructions(r.get("recipeInstructions")),
        "times": {"prep": units.iso_minutes(_text(r.get("prepTime"))),
                  "cook": units.iso_minutes(_text(r.get("cookTime"))),
                  "total": units.iso_minutes(_text(r.get("totalTime")))},
        "image": _image(r.get("image")),
        "category": _text(r.get("recipeCategory")),
        "cuisine": _text(r.get("recipeCuisine")),
    }


def parse(html: str) -> dict:
    p = _Parser()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: S110 — malformed HTML: keep whatever was parsed so far
        pass
    recipes = []
    for block in p.ld:
        try:
            recipes += _find_recipes(json.loads(block.strip().strip(";")))
        except (json.JSONDecodeError, ValueError):
            continue
    lines = [" ".join(x.split()) for x in "".join(p.parts).split("\n")]
    text = "\n".join(x for x in lines if x)
    m = p.meta
    return {
        "recipes": [recipe_from_jsonld(r) for r in recipes],
        "title": (m.get("og:title") or p.title or "").strip(),
        "site": m.get("og:site_name"),
        "image": m.get("og:image") or m.get("twitter:image"),
        "author": m.get("author") or m.get("article:author"),
        "description": m.get("og:description") or m.get("description"),
        "text": text,
    }


def jsonld_as_text(r: dict) -> str:
    """Render the structured recipe as plain text for the extractor (and for grounding checks)."""
    parts = [r["name"]]
    if r["author"]:
        parts.append(f"By {r['author']}")
    if r["yield"]:
        parts.append(f"Yield: {r['yield']}")
    for k, v in r["times"].items():
        if v:
            parts.append(f"{k.title()} time: {units.fmt_minutes(v)}")
    if r["description"]:
        parts.append(r["description"])
    parts.append("Ingredients:")
    parts += r["ingredients"]
    parts.append("Instructions:")
    parts += [f"{n}. {s}" for n, s in enumerate(r["instructions"], 1)]
    return "\n".join(parts)
