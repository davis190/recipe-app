"""House preferences (SPEC §7): confirmed statements like "dislikes broccoli" or "finds cinnamon strong".

- They belong to the viewer's household, for the whole household or one person in it. Sharing a cookbook never
  shares them; only the household's own people see them.
- Nothing is saved without a yes: after feedback the agent proposes a candidate (stored on the feedback) and the
  person who gave the feedback answers *Household* / *Just me* / a family member / *No*.
- Preferences only ever *suggest*. Code finds conflicts — a preference's ingredient words all appear in one of
  the recipe's ingredients — and the owner can ask for a variation. Nothing is applied automatically.

Items (data table):
  HH#<hid>       PREF#<prefid>            statement, items [ingredient phrases], pid (None = whole household), by, at
  RECIPE#<rid>   PREFOFF#<hid>#<prefid>   "not for this recipe" (dismissed suggestion)
"""

from __future__ import annotations

from recipeagent import db
from recipeagent.domain import dedupe, ids, people
from recipeagent.domain.errors import Invalid, NotFound

MAX_PER_HOUSEHOLD = 50
MAX_ITEMS = 5


def _clean_items(items) -> list[str]:
    if isinstance(items, str):
        items = items.split(",")
    if not isinstance(items, list):
        raise Invalid("items must be a list of ingredients.")
    out = []
    for x in items:
        x = " ".join(str(x or "").lower().split())[:60]
        if x and dedupe.words(x) and x not in out:
            out.append(x)
    return out[:MAX_ITEMS]


def _scope_pid(actor: dict, scope) -> str | None:
    """'household' → None; a pid → that person (must be in the actor's household); 'me' → the actor."""
    if scope in (None, "", "household"):
        return None
    if scope == "me":
        return actor["pid"]
    return people.same_household(actor, str(scope))["pid"]


def add(actor: dict, statement, items, scope=None, *, from_fb: str | None = None) -> dict:
    statement = ids.name(statement, what="Preference", max_len=120)
    items = _clean_items(items)
    if not items:
        raise Invalid("Say which ingredient it's about (e.g. broccoli).")
    hid = actor["household"]
    if len(db.data().query(f"HH#{hid}", "PREF#")) >= MAX_PER_HOUSEHOLD:
        raise Invalid(f"A household can have up to {MAX_PER_HOUSEHOLD} preferences.")
    prefid = ids.new_id("pf")
    p = {"pk": f"HH#{hid}", "sk": f"PREF#{prefid}", "prefid": prefid, "statement": statement, "items": items,
         "pid": _scope_pid(actor, scope), "by": actor["pid"], "at": ids.now()}
    if from_fb:
        p["from_fb"] = from_fb
    db.data().put(p)
    return public(p)


def _who(p: dict, names: dict | None = None) -> str:
    if not p.get("pid"):
        return "Household"
    if names is not None and p["pid"] in names:
        return names[p["pid"]]
    person = people.get(p["pid"])
    return person["name"] if person else "Someone"


def public(p: dict, names: dict | None = None) -> dict:
    return {"prefid": p["prefid"], "statement": p["statement"], "items": p["items"], "pid": p.get("pid"),
            "who": _who(p, names)}


def _rows(hid: str) -> list[dict]:
    return db.data().query(f"HH#{hid}", "PREF#")


def list_for(actor: dict) -> list[dict]:
    names = {x["pid"]: x["name"] for x in people.household_members(actor["household"])}
    out = [public(p, names) for p in _rows(actor["household"])]
    out.sort(key=lambda x: (x["pid"] is not None, x["who"].lower(), x["statement"].lower()))
    return out


def get(actor: dict, prefid: str) -> dict:
    p = db.data().get(f"HH#{actor['household']}", f"PREF#{prefid}")
    if not p:
        raise NotFound("Preference not found.")
    return p


def delete(actor: dict, prefid: str) -> None:
    get(actor, prefid)
    db.data().delete(f"HH#{actor['household']}", f"PREF#{prefid}")


# ── conflicts (code, never the model) ──────────────────────────────────────

def matches(pref_items: list[str], ingredient_item: str) -> bool:
    have = set(dedupe.words(ingredient_item))
    return any((need := set(dedupe.words(x))) and need <= have for x in pref_items)


def conflicts(actor: dict, rid: str, doc: dict, addressed: list[str] | None = None) -> list[dict]:
    """Preferences of the actor's household that this version runs into, with the ingredients involved.
    Skips ones this version already addresses (a variation made for them) and ones dismissed for the recipe."""
    hid = actor["household"]
    rows = _rows(hid)
    if not rows:
        return []
    off = {r["sk"].rsplit("#", 1)[1] for r in db.data().query(f"RECIPE#{rid}", f"PREFOFF#{hid}#")}
    skip = off | set(addressed or [])
    names = {x["pid"]: x["name"] for x in people.household_members(hid)}
    out = []
    for p in rows:
        if p["prefid"] in skip:
            continue
        hits = [i["item"] for i in doc.get("ingredients") or [] if matches(p["items"], i.get("item") or "")]
        if hits:
            out.append(public(p, names) | {"ingredients": hits})
    return out


def dismiss(actor: dict, rid: str, prefid: str) -> None:
    from recipeagent.domain import recipes

    recipes.require(actor, rid, "viewer")
    get(actor, prefid)
    db.data().put({"pk": f"RECIPE#{rid}", "sk": f"PREFOFF#{actor['household']}#{prefid}", "at": ids.now()})


def transfer(old: dict, new_hid: str, new_pid: str) -> None:
    """Account merge: the solo household's preferences were that one person's, so they move to the family
    household scoped to the profile they merged into."""
    t = db.data()
    for p in _rows(old["household"]):
        t.delete(p["pk"], p["sk"])
        t.put({**p, "pk": f"HH#{new_hid}", "pid": new_pid})
