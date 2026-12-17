"""Display view of a stored recipe at a scale and unit system: quantity strings, times, temps, and the table.

Unit systems: "both" (default, like the reference image: "4 oz (115 g)"), "us", "metric". All math is in units.py.
"""

from __future__ import annotations

from recipeagent.domain import table, units

SYSTEMS = ("both", "us", "metric")


METRIC = ("g", "kg", "ml", "l")


def _num(qty: float, metric: bool) -> str:
    return f"{round(qty, 1):g}" if metric else units.fmt_us(qty)


def _original(lo: float, hi: float | None, raw_unit: str | None) -> str:
    """The amount in the source's own unit, scaled: '1/2 cup', '1–2 tbsp', '115 g', '2'."""
    u = units.unit(raw_unit)
    if u and u.key in METRIC:
        key = "g" if u.dim == "mass" else "ml"
        mult = 1000 if u.key in ("kg", "l") else 1
        if hi and hi != lo:
            return f"{_num(lo * mult, True)}–{units.fmt_metric(hi * mult, key, exact=True)}"
        return units.fmt_metric(lo * mult, key, exact=True)
    num = f"{_num(lo, False)}–{_num(hi, False)}" if hi and hi != lo else _num(lo, False)
    if not raw_unit:
        return num
    label = u.key if u and u.dim != "other" else raw_unit           # "Tbs." → "tbsp"; "shot" stays "shot"
    if (hi or lo) > 1:
        label = _plural(label)
    return f"{num} {label}"


# Count words that read wrong in the singular ("4 clove garlic"). Anything else is shown as the source wrote it.
COUNT_PLURALS = {"cup": "cups", "clove": "cloves", "can": "cans", "slice": "slices", "sprig": "sprigs",
                 "stalk": "stalks", "bunch": "bunches", "package": "packages", "pkg": "packages", "head": "heads",
                 "piece": "pieces", "pinch": "pinches", "jar": "jars", "bag": "bags", "stick": "sticks",
                 "handful": "handfuls", "sheet": "sheets", "bottle": "bottles", "box": "boxes", "dash": "dashes",
                 "leaf": "leaves", "fillet": "fillets", "strip": "strips", "envelope": "envelopes", "drop": "drops"}


def _plural(label: str) -> str:
    return COUNT_PLURALS.get(label.lower(), label)


def amount(ing: dict, scale: float = 1.0, system: str = "both") -> str:
    """The quantity part of an ingredient line, e.g. '1/2 cup (120 g)'. Empty when there is no amount."""
    q = ing.get("qty")
    if q is None:
        return "to taste" if ing.get("amount") == "to_taste" else ""
    lo, hi = q * scale, (ing["qty_max"] * scale if ing.get("qty_max") else None)
    original = _original(lo, hi, ing.get("unit"))
    u = units.unit(ing.get("unit"))
    if u and u.key in METRIC:                                   # source is metric: offer US as the conversion
        us = _us_from_metric(lo, u)
        return {"metric": original, "us": us}.get(system, f"{original} ({us})")
    metric = ing.get("metric")
    m = units.fmt_metric(metric["qty"] * scale, metric["unit"],
                         exact=metric["prov"] == "stated" and scale == 1) if metric else None
    if system == "us" or not m:
        return original
    return m if system == "metric" else f"{original} ({m})"


def _us_from_metric(qty: float, u: units.Unit) -> str:
    if u.dim == "mass":
        q, key = units.best_us_mass(units.to_g(qty, u))
    else:
        q, key = units.best_us_volume(units.to_ml(qty, u))
    return f"{units.fmt_us(q)} {key}"


def _temp(t: dict | None, system: str) -> str | None:
    if not t:
        return None
    f, c = f"{t['f']}°F", f"{t['c']}°C"
    return f if system == "us" else c if system == "metric" else f"{f} ({c})"


def view(doc: dict, *, scale: float = 1.0, system: str = "both") -> dict:
    system = system if system in SYSTEMS else "both"
    scale = scale if 0.05 <= scale <= 20 else 1.0
    ings = []
    for i in doc["ingredients"]:
        a = amount(i, scale, system)
        ings.append({"id": i["id"], "amount": a, "item": i["item"], "note": i.get("note"), "group": i.get("group"),
                     "aisle": i.get("aisle"), "text": i["text"], "prov": i.get("prov"),
                     "estimated": bool(i.get("metric") and i["metric"]["prov"] == "derived" and system != "us")})
    steps = []
    ing_ids = {i["id"] for i in doc["ingredients"]}
    for s in doc["steps"]:
        t = s.get("time")
        steps.append({"id": s["id"], "kind": s["kind"], "action": s["action"], "detail": s["detail"],
                      "inputs": [x for x in s.get("inputs") or [] if x in ing_ids],
                      "temp": _temp(s.get("temp"), system),
                      "time": units.fmt_minutes(t["min"], t.get("max")) if t else None})
    servings = doc["servings"]
    sv = servings.get("value")
    times = {k: {"text": units.fmt_minutes(v["min"], v.get("max")), "prov": v["prov"]} for k, v in doc["times"].items()}
    return {"title": doc["title"], "summary": doc.get("summary"),
            "servings": {"value": round(sv * scale, 2) if sv else None, "base": sv, "text": servings.get("text"),
                         "prov": servings["prov"]},
            "times": times, "equipment": [e["name"] for e in doc.get("equipment") or []],
            "ingredients": ings, "steps": steps, "instructions": doc.get("instructions") or [],
            "notes": doc.get("notes") or [], "review": doc.get("review") or [], "table": table.layout(doc),
            "read_from": doc.get("read_from"),
            "scale": scale, "system": system}
