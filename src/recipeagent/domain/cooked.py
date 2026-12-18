"""Cooked it + kitchen notes on a recipe.

- An entry is logged by a person for their household: `cooked` (with the day it was cooked) and/or a `note`
  ("doubled the garlic, kids loved it"). Anyone who can see the recipe can add one; only the person who wrote it
  can delete it.
- Who sees an entry: the same people who'd see the writer's rating (ratings.visible — your household, members of
  a cookbook holding the recipe that you're in, and their families when they share them). Never on public links.
- "Cooked before" is per household: your household logged it, or someone in it rated the recipe (you only rate
  what you've made). Listings and search read `CB#<cbid> ENTRY#<rid>.cooked` = {hid: last day}.

Items (data table):
  RECIPE#<rid>  COOKED#<cid>        cid, pid (who wrote it), hid, cooked (bool), day (yyyy-mm-dd), note, at
  PERSON#<pid>  COOKED#<rid>#<cid>  (reverse index: account merges)
  CB#<cbid>     ENTRY#<rid>.cooked  {hid: last cooked day}
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from recipeagent import db
from recipeagent.domain import ids, people, ratings
from recipeagent.domain.errors import Forbidden, Invalid, NotFound

MAX_NOTE = 1000


def _rows(rid: str) -> list[dict]:
    return db.data().query(f"RECIPE#{rid}", "COOKED#")


def _sync_entries(rid: str) -> None:
    from recipeagent.domain import recipes

    last: dict[str, str] = {}
    for r in _rows(rid):
        if r.get("cooked"):
            last[r["hid"]] = max(last.get(r["hid"], ""), r["day"])
    t = db.data()
    for cbid in recipes.cookbooks_of(rid):
        if (e := t.get(f"CB#{cbid}", f"ENTRY#{rid}")) and (e.get("cooked") or {}) != last:
            t.put({**e, "cooked": last})


def _day(value) -> str:
    today = datetime.now(UTC).date()
    if value in (None, ""):
        return today.isoformat()
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise Invalid("Pick the day you cooked it.")
    try:
        d = date.fromisoformat(value)
    except ValueError:
        raise Invalid("Pick the day you cooked it.") from None
    if d > today + timedelta(1) or d.year < 1900:                   # +1: the cook's time zone may be ahead of UTC
        raise Invalid("That day is in the future.")
    return d.isoformat()


def add(actor: dict, rid: str, *, cooked: bool, day=None, note=None) -> dict:
    from recipeagent.domain import recipes

    recipes.require(actor, rid, "viewer")
    text = " ".join(str(note or "").split()) if note is not None else ""
    if note is not None and not isinstance(note, str):
        raise Invalid("A note must be text.")
    if len(text) > MAX_NOTE:
        raise Invalid(f"Keep notes under {MAX_NOTE} characters.")
    if not cooked and not text:
        raise Invalid("Write a note or mark it cooked.")
    cid = ids.new_id("ck")
    row = {"pk": f"RECIPE#{rid}", "sk": f"COOKED#{cid}", "cid": cid, "pid": actor["pid"], "hid": actor["household"],
           "cooked": bool(cooked), "day": _day(day) if cooked else datetime.now(UTC).date().isoformat(),
           "note": text, "at": ids.now()}
    t = db.data()
    t.put(row)
    t.put({"pk": f"PERSON#{actor['pid']}", "sk": f"COOKED#{rid}#{cid}", "rid": rid, "cid": cid})
    if cooked:
        _sync_entries(rid)
    return summary(actor, rid)


def remove(actor: dict, rid: str, cid: str) -> dict:
    t = db.data()
    row = t.get(f"RECIPE#{rid}", f"COOKED#{cid}")
    if not row:
        raise NotFound("That note is gone.")
    from recipeagent.domain import recipes

    recipes.require(actor, rid, "viewer")
    if row["pid"] != actor["pid"]:
        raise Forbidden("Only the person who wrote it can delete it.")
    t.delete(f"RECIPE#{rid}", f"COOKED#{cid}")
    t.delete(f"PERSON#{actor['pid']}", f"COOKED#{rid}#{cid}")
    _sync_entries(rid)
    return summary(actor, rid)


def summary(actor: dict, rid: str) -> dict:
    """{count, last} for the actor's household, and the entries the actor may see (newest first)."""
    allowed = ratings.visible(actor, rid)
    hh = {p["pid"] for p in people.household_members(actor["household"])}
    rows = sorted(_rows(rid), key=lambda r: (r["day"], r["at"]), reverse=True)
    ours = [r for r in rows if r["hid"] == actor["household"] and r.get("cooked")]
    rated = bool(hh & set(_rated_by(rid)))
    names: dict[str, str] = {}

    def name(pid: str) -> str:
        if pid not in names:
            p = people.get(pid)
            names[pid] = p["name"] if p else "Someone"
        return names[pid]

    entries = [{"cid": r["cid"], "by": name(r["pid"]), "you": r["pid"] == actor["pid"], "cooked": r.get("cooked", False),
                "day": r["day"], "note": r.get("note") or ""} for r in rows if r["pid"] in allowed][:100]
    return {"count": len(ours), "last": ours[0]["day"] if ours else None, "before": bool(ours) or rated,
            "entries": entries}


def _rated_by(rid: str) -> list[str]:
    return [r["pid"] for r in db.data().query(f"RECIPE#{rid}", "RATING#")]


def cooked_before(actor: dict, entry: dict, household: set[str]) -> bool:
    """For listings: the household logged it, or someone in it rated the main version."""
    return actor["household"] in (entry.get("cooked") or {}) or bool(household & set(entry.get("ratings") or {}))


# ── account merge ───────────────────────────────────────────────────────────

def transfer(old_pid: str, new_pid: str, new_hid: str) -> None:
    """A solo account merged into a family profile: its entries become the profile's household's."""
    t = db.data()
    touched = set()
    for ref in t.query(f"PERSON#{old_pid}", "COOKED#"):
        row = t.get(f"RECIPE#{ref['rid']}", f"COOKED#{ref['cid']}")
        t.delete(f"PERSON#{old_pid}", ref["sk"])
        if row:
            t.put({**row, "pid": new_pid, "hid": new_hid})
            t.put({"pk": f"PERSON#{new_pid}", "sk": ref["sk"], "rid": ref["rid"], "cid": ref["cid"]})
            touched.add(ref["rid"])
    for rid in touched:
        _sync_entries(rid)
