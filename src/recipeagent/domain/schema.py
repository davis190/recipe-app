"""Recipe schema: what the extractor must return, and the code that turns it into a stored recipe (SPEC §5).

The model returns EXTRACTION (enforced with structured outputs). `normalize()` then — in code, never the model:
  • checks that stated ingredient lines and quantities really appear in the source text (grounding),
  • downgrades `inferred` values without evidence to `missing`,
  • derives metric amounts, °C/°F and total time (prov "derived"),
  • builds the "Needs review" list, and validates the step graph with the table layout.

Provenance values: stated | derived | inferred | missing.
"""

from __future__ import annotations

import re
import unicodedata

from recipeagent.domain import table, units

AISLES = ["produce", "meat & seafood", "dairy & eggs", "bakery", "pantry", "baking", "spices", "canned & jarred",
          "frozen", "beverages", "other"]


def _nullable(t: str) -> dict:
    """Bedrock caps a structured-output schema at 16 union-typed fields, so "absent" is 0 / "" instead of null.
    `_absent_to_none` converts back before anything else reads the draft."""
    return {"type": t}


_NUMERIC = {"qty", "qty_max", "metric_qty", "temp_f", "temp_c", "time_min", "time_max", "min", "max", "value"}


def _absent_to_none(x, key: str = ""):
    if isinstance(x, dict):
        return {k: _absent_to_none(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [_absent_to_none(v) for v in x]
    if isinstance(x, str) and not x.strip():
        return None
    if key in _NUMERIC and isinstance(x, int | float) and x <= 0:
        return None
    return x


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_PROV = {"type": "string", "enum": ["stated", "inferred", "missing"]}
_TIME = _obj({"min": _nullable("number"), "max": _nullable("number"), "prov": _PROV, "evidence": _nullable("string")})

EXTRACTION = _obj({
    "recipes": {"type": "array", "items": _obj({
        "title": {"type": "string"},
        "summary": _nullable("string"),
        "servings": _obj({"value": _nullable("number"), "text": _nullable("string"), "prov": _PROV,
                          "evidence": _nullable("string")}),
        "times": _obj({"prep": _TIME, "cook": _TIME, "total": _TIME}),
        "equipment": {"type": "array", "items": _obj({
            "name": {"type": "string"}, "prov": {"type": "string", "enum": ["stated", "inferred"]},
            "evidence": _nullable("string")})},
        "ingredients": {"type": "array", "items": _obj({
            "id": {"type": "string"},
            "text": {"type": "string"},
            "qty": _nullable("number"),
            "qty_max": _nullable("number"),
            "unit": _nullable("string"),
            "item": {"type": "string"},
            "note": _nullable("string"),
            "amount": {"type": "string", "enum": ["stated", "to_taste", "not_given"]},
            "metric_qty": _nullable("number"),
            "metric_unit": _nullable("string"),
            "group": _nullable("string"),
            "aisle": {"type": "string", "enum": AISLES}})},
        "steps": {"type": "array", "items": _obj({
            "id": {"type": "string"},
            "kind": {"type": "string", "enum": ["prep", "step"]},
            "action": {"type": "string"},
            "detail": {"type": "string"},
            "inputs": {"type": "array", "items": {"type": "string"}},
            "temp_f": _nullable("number"),
            "temp_c": _nullable("number"),
            "time_min": _nullable("number"),
            "time_max": _nullable("number")})},
        "instructions": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "array", "items": {"type": "string"}},
        "creator": _obj({"name": _nullable("string"), "handle": _nullable("string")}),
        "questions": {"type": "array", "items": {"type": "string"}},
    })},
    "no_recipe_reason": _nullable("string"),
    "transcript": {"type": "string"},
})


# ── grounding ────────────────────────────────────────────────────────────────
_VULGAR = {"¼": " 1/4", "½": " 1/2", "¾": " 3/4", "⅓": " 1/3", "⅔": " 2/3", "⅛": " 1/8", "⅜": " 3/8",
           "⅝": " 5/8", "⅞": " 7/8", "⅕": " 1/5"}


def _norm(s: str) -> str:
    for k, v in _VULGAR.items():
        s = s.replace(k, v)
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[^\w/.\s]", " ", s)
    return " ".join(s.split())


def _tokens(s: str) -> set[str]:
    return {t for t in _norm(s).split() if len(t) > 1 or t.isdigit()}


def grounded(line: str, source_norm: str, source_tokens: set[str]) -> bool:
    """The line appears in the source verbatim (normalized), or ≥ 85% of its words do."""
    n = _norm(line)
    if not n:
        return False
    if n in source_norm:
        return True
    toks = _tokens(line)
    return bool(toks) and len(toks & source_tokens) / len(toks) >= 0.85


def _numbers_in(text: str) -> list[float]:
    t = _norm(text)
    out: list[float] = []
    for m in re.finditer(r"(\d+)\s+(\d+)/(\d+)|(\d+)/(\d+)|(\d+(?:\.\d+)?)", t):
        if m.group(1):
            out.append(int(m.group(1)) + int(m.group(2)) / int(m.group(3)))
        elif m.group(4):
            out.append(int(m.group(4)) / int(m.group(5)))
        else:
            out.append(float(m.group(6)))
    return out


def _whole(x: float) -> float:
    return int(x) if float(x).is_integer() else round(float(x), 1)      # 54.5 °C stays 54.5


def _number_in(x: float, text: str) -> bool:
    return any(abs(x - n) < 0.011 * max(1.0, abs(x)) for n in _numbers_in(text))


# ── normalize ────────────────────────────────────────────────────────────────

def _field(value, prov: str, evidence: str | None = None) -> dict:
    out = {"value": value, "prov": prov}
    if evidence:
        out["evidence"] = evidence[:200]
    return out


def _time(t: dict | None) -> dict:
    t = t or {}
    prov = t.get("prov") or "missing"
    if prov == "inferred" and not t.get("evidence"):
        prov = "missing"
    if prov == "missing" or t.get("min") is None:
        return {"min": None, "max": None, "prov": "missing"}
    out = {"min": round(t["min"]), "max": round(t["max"]) if t.get("max") else None, "prov": prov}
    if t.get("evidence"):
        out["evidence"] = t["evidence"][:200]
    return out


def normalize(draft: dict, source_text: str, *, jsonld_times: dict | None = None) -> dict:
    """One extracted recipe → stored version document (ids, provenance, derived values, review list)."""
    draft = _absent_to_none(draft)
    src = _norm(source_text)
    src_tokens = _tokens(source_text)
    review: list[dict] = []

    title = (draft.get("title") or "").strip() or "Untitled recipe"

    sv = draft.get("servings") or {}
    sprov = sv.get("prov") or "missing"
    if sprov == "inferred" and not sv.get("evidence"):
        sprov = "missing"
    value = sv.get("value") if sprov != "missing" else None
    said = f"{sv.get('text') or ''} {sv.get('evidence') or ''}"
    if value is not None and sprov == "stated" and _numbers_in(said) and not _number_in(value, said):
        value = _numbers_in(said)[0]          # "Serves 2-3" → 2 (text keeps the range); never the model's average
    servings = _field(value, sprov, sv.get("evidence"))
    if sv.get("text"):
        servings["text"] = sv["text"]
    if servings["value"] is None:
        servings["prov"] = "missing"
        review.append({"field": "servings", "reason": "The source doesn't say how many servings this makes."})

    times = {k: _time((draft.get("times") or {}).get(k)) for k in ("prep", "cook", "total")}
    for k, minutes in (jsonld_times or {}).items():           # structured data on the page wins (stated)
        if minutes and k in times:
            times[k] = {"min": minutes, "max": None, "prov": "stated", "evidence": "recipe data on the page"}
    if times["total"]["prov"] == "missing" and times["prep"]["min"] and times["cook"]["min"]:
        lo = times["prep"]["min"] + times["cook"]["min"]
        hi = times["prep"]["min"] + (times["cook"]["max"] or times["cook"]["min"])
        times["total"] = {"min": lo, "max": hi if hi != lo else None, "prov": "derived"}
    if times["total"]["prov"] == "missing":
        review.append({"field": "times.total", "reason": "Total time isn't given in the source."})

    equipment = []
    for e in draft.get("equipment") or []:
        if e.get("prov") == "inferred" and not e.get("evidence"):
            continue
        equipment.append(_field(e["name"], e.get("prov") or "stated", e.get("evidence")) | {"name": e["name"]})

    # ingredients: unique ids, grounding, metric
    seen: set[str] = set()
    ingredients = []
    for n, ing in enumerate(draft.get("ingredients") or [], 1):
        iid = ing.get("id") or f"i{n}"
        if iid in seen:
            iid = f"i{n}_{len(seen)}"
        seen.add(iid)
        line = ing.get("text") or ""
        out = {"id": iid, "text": line, "item": ing.get("item") or line, "note": ing.get("note"),
               "group": ing.get("group"), "aisle": ing.get("aisle") or "other", "amount": ing.get("amount") or "stated",
               "qty": ing.get("qty"), "qty_max": ing.get("qty_max"), "unit": ing.get("unit"), "prov": "stated"}
        if not grounded(line, src, src_tokens):
            out["prov"] = "unverified"
            review.append({"field": f"ingredients.{iid}", "reason": f"I couldn't find “{line}” in the source — check it."})
        if out["qty"] is not None and not _number_in(out["qty"], line):
            review.append({"field": f"ingredients.{iid}.qty",
                           "reason": f"The amount for {out['item']} doesn't match the source line “{line}”."})
        if out["amount"] == "not_given" or (out["qty"] is None and out["amount"] == "stated"):
            out["amount"] = "not_given"
            out["qty"] = out["qty_max"] = None
            review.append({"field": f"ingredients.{iid}.qty", "reason": f"No amount is given for {out['item']}."})
        out["metric"] = _metric(ing, out, line)
        ingredients.append(out)

    steps = []
    sseen: set[str] = set()
    for n, s in enumerate(draft.get("steps") or [], 1):
        sid = s.get("id") or f"s{n}"
        if sid in sseen or sid in seen:
            sid = f"s{n}_{len(sseen)}"
        sseen.add(sid)
        st = {"id": sid, "kind": s.get("kind") or "step", "action": (s.get("action") or "").strip(),
              "detail": (s.get("detail") or "").strip(), "inputs": list(s.get("inputs") or [])}
        if st["kind"] == "prep":
            st["inputs"] = []
        f, c = s.get("temp_f"), s.get("temp_c")
        if f and c and _number_in(f, source_text) != _number_in(c, source_text):
            if _number_in(f, source_text):     # the other one is the model's own conversion: code converts
                c = None
            else:
                f = None
        if f or c:
            st["temp"] = {"f": _whole(f) if f else units.c_to_f(c), "c": _whole(c) if c else units.f_to_c(f),
                          "prov": "stated" if f and c else "derived"}
        if s.get("time_min"):
            st["time"] = {"min": s["time_min"], "max": s.get("time_max")}
        steps.append(st)

    prep_ids = {s["id"] for s in steps if s["kind"] == "prep"}
    for st in steps:                                   # prep rows are full-width; they're never a step's input
        st["inputs"] = [x for x in st["inputs"] if x not in prep_ids]

    for q in draft.get("questions") or []:
        review.append({"field": "general", "reason": q})

    doc = {"title": title, "summary": draft.get("summary"), "servings": servings, "times": times,
           "equipment": equipment, "ingredients": ingredients, "steps": steps,
           "instructions": [x for x in draft.get("instructions") or [] if x.strip()],
           "notes": [x for x in draft.get("notes") or [] if x.strip()], "review": review}
    t = table.layout(doc)
    doc["table_issues"] = t["issues"]
    return doc


def _metric(raw: dict, out: dict, line: str) -> dict | None:
    """Stated metric if the model found one that really is in the line; else derived by code; else None."""
    mq, mu = raw.get("metric_qty"), raw.get("metric_unit")
    if mq is not None and mu and _number_in(mq, line):
        mu_u = units.unit(mu)
        if mu_u and mu_u.key in ("g", "kg", "ml", "l"):
            return {"qty": mq, "unit": mu_u.key, "prov": "stated"}
    q, u = out["qty"], units.unit(out["unit"])
    if q is None or not u or u.dim == "other":
        return None
    if u.key in ("g", "kg", "ml", "l"):
        return None                                   # already metric
    if (g := units.to_g(q, u, out["item"])) is not None:
        return {"qty": round(g, 1), "unit": "g", "prov": "derived"}
    return {"qty": round(units.to_ml(q, u), 1), "unit": "ml", "prov": "derived"}
