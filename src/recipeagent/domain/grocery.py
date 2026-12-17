"""Grocery list on the recipe (SPEC §8): the shown version's ingredients at the chosen scale, grouped by aisle.

Quantities are scaled and formatted by code (render.amount). The same item listed twice in one unit ("2 tbsp
butter" for the crust and "4 tbsp butter" for the filling) is combined; anything else stays separate rather than
guessing a conversion. Check-offs are saved per person and recipe and cleared by "New trip".

Items (data table):
  RECIPE#<rid>  GROCERY#<pid>    checked [item keys], at
"""

from __future__ import annotations

from recipeagent import db
from recipeagent.domain import dedupe, ids, recipes, render, schema, units
from recipeagent.domain.errors import Invalid

AISLE_LABEL = {"produce": "Produce", "meat & seafood": "Meat & seafood", "dairy & eggs": "Dairy & eggs",
               "bakery": "Bakery", "pantry": "Pantry", "baking": "Baking", "spices": "Spices",
               "canned & jarred": "Canned & jarred", "frozen": "Frozen", "beverages": "Beverages", "other": "Other"}


def _key(i: dict) -> str:
    """Stable across versions and scales: the item's words plus its unit (so checks survive a variation)."""
    u = units.unit(i.get("unit"))
    return " ".join(dedupe.words(i["item"])) + "|" + (u.key if u else (i.get("unit") or ""))


def build(doc: dict, *, scale: float = 1.0, system: str = "both") -> list[dict]:
    """[{aisle, label, items: [{key, amount, item, note}]}] in store order."""
    merged: dict[str, dict] = {}
    for i in doc["ingredients"]:
        k = _key(i)
        if k in merged and merged[k]["qty"] is not None and i.get("qty") is not None and not i.get("qty_max") \
                and not merged[k].get("qty_max"):
            merged[k]["qty"] += i["qty"]
            if i.get("metric") and merged[k].get("metric"):
                merged[k]["metric"] = {**merged[k]["metric"], "qty": merged[k]["metric"]["qty"] + i["metric"]["qty"]}
            continue
        if k in merged:
            k = f"{k}#{i['id']}"
        merged[k] = {**i, "key": k}
    groups: dict[str, list] = {}
    for i in merged.values():
        aisle = i.get("aisle") if i.get("aisle") in AISLE_LABEL else "other"
        qty = i.get("qty_max") or i.get("qty")       # buy for the top of a range
        groups.setdefault(aisle, []).append({"key": i["key"], "amount": render.amount(i, scale, system),
                                             "item": i["item"], "note": i.get("note"),
                                             "qty": round(qty * scale, 3) if qty is not None else None,
                                             "unit": i.get("unit") or None})
    return [{"aisle": a, "label": AISLE_LABEL[a], "items": groups[a]} for a in schema.AISLES if a in groups]


def text(title: str, groups: list[dict], servings: float | None, checked: set[str] | None = None) -> str:
    """Plain text for Copy / Share (Reminders, Notes): unchecked items only."""
    checked = checked or set()
    head = f"{title}" + (f" (serves {servings:g})" if servings else "")
    out = [head]
    for g in groups:
        rows = [i for i in g["items"] if i["key"] not in checked]
        if rows:
            out.append("")
            out.append(g["label"])
            out += [f"- {' '.join(x for x in (i['amount'], i['item']) if x)}" for i in rows]
    return "\n".join(out)


def checked(actor: dict, rid: str) -> set[str]:
    row = db.data().get(f"RECIPE#{rid}", f"GROCERY#{actor['pid']}")
    return set(row["checked"]) if row else set()


def check(actor: dict, rid: str, key, on: bool) -> set[str]:
    recipes.require(actor, rid, "viewer")
    if not isinstance(key, str) or not key or len(key) > 300:
        raise Invalid("Pick an item.")
    cur = checked(actor, rid)
    cur = cur | {key} if on else cur - {key}
    db.data().put({"pk": f"RECIPE#{rid}", "sk": f"GROCERY#{actor['pid']}", "checked": sorted(cur)[:300],
                   "at": ids.now()})
    return cur


def new_trip(actor: dict, rid: str) -> None:
    recipes.require(actor, rid, "viewer")
    db.data().delete(f"RECIPE#{rid}", f"GROCERY#{actor['pid']}")


def for_view(actor: dict, rid: str, doc: dict, *, scale: float, system: str) -> dict:
    groups = build(doc, scale=scale, system=system)
    done = checked(actor, rid)
    keys = {i["key"] for g in groups for i in g["items"]}
    sv = (doc.get("servings") or {}).get("value")
    return {"groups": groups, "checked": sorted(done & keys),
            "text": text(doc["title"], groups, round(sv * scale, 2) if sv else None, done)}
