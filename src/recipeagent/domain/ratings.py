"""Ratings: awesome / good / meh / bad per (version, person). They belong to the recipe, so they're the same in
every cookbook holding it (SPEC §7).

- Who can rate: anyone who can see the recipe, for themselves and for people in their household (`rated_by`
  records who clicked). One current rating per (version, person); rating again replaces it; None clears it.
- Who sees a rating — the viewer sees it when the rater is
  • in the viewer's household; or
  • a member of a cookbook holding the recipe that the viewer is also a member of; or
  • in the household of such a member whose membership has `show_family_ratings` on.
  Hidden ratings are left out of responses entirely.

Items (data table):
  RECIPE#<rid>  RATING#V<nnnn>#<pid>   pid, n, value, rated_by, at
  PERSON#<pid>  RATED#<rid>#V<nnnn>    (reverse index: account merges)
  CB#<cbid>     ENTRY#<rid>.ratings    {pid: value} for the main version (listings and search)
"""

from __future__ import annotations

from recipeagent import db
from recipeagent.domain import ids, people
from recipeagent.domain.errors import Invalid, NotFound

VALUES = ("awesome", "good", "meh", "bad")
SCORE = {"awesome": 3, "good": 2, "meh": 1, "bad": 0}


def _sk(n: int, pid: str) -> str:
    return f"RATING#V{n:04d}#{pid}"


def rows(rid: str, n: int) -> list[dict]:
    return db.data().query(f"RECIPE#{rid}", f"RATING#V{n:04d}#")


def main_map(rid: str, n: int) -> dict[str, str]:
    return {r["pid"]: r["value"] for r in rows(rid, n)}


def _sync_entries(rid: str) -> None:
    from recipeagent.domain import recipes

    t = db.data()
    m = t.get(f"RECIPE#{rid}", "META")
    if not m:
        return
    current = main_map(rid, m["main"])
    for cbid in recipes.cookbooks_of(rid):
        if (e := t.get(f"CB#{cbid}", f"ENTRY#{rid}")) and e.get("ratings") != current:
            t.put({**e, "ratings": current})


def rate(actor: dict, rid: str, pid: str, value: str | None, n: int | None = None) -> dict | None:
    from recipeagent.domain import recipes

    m, _ = recipes.require(actor, rid, "viewer")
    target = actor if pid == actor["pid"] else people.same_household(actor, pid)
    if value is not None and value not in VALUES:
        raise Invalid("Rating must be awesome, good, meh or bad.")
    n = int(n or m["main"])
    if not 1 <= n <= m["versions"]:
        raise NotFound("Version not found.")
    t = db.data()
    if value is None:
        t.delete(f"RECIPE#{rid}", _sk(n, target["pid"]))
        t.delete(f"PERSON#{target['pid']}", f"RATED#{rid}#V{n:04d}")
        row = None
    else:
        row = {"pk": f"RECIPE#{rid}", "sk": _sk(n, target["pid"]), "pid": target["pid"], "n": n, "value": value,
               "rated_by": actor["pid"], "at": ids.now()}
        t.put(row)
        t.put({"pk": f"PERSON#{target['pid']}", "sk": f"RATED#{rid}#V{n:04d}", "rid": rid, "n": n})
    if n == m["main"]:
        _sync_entries(rid)
    return row


# ── visibility ──────────────────────────────────────────────────────────────

def _member_rows(cbid: str) -> list[dict]:
    return db.data().query(f"CB#{cbid}", "MEMBER#")


def visible_in_cookbooks(actor: dict, cbids: list[str]) -> set[str]:
    """People whose ratings `actor` may see on a recipe held by the cookbooks `cbids` (the actor's own ones)."""
    seen = {p["pid"] for p in people.household_members(actor["household"])}
    families: set[str] = set()
    for cbid in cbids:
        rows_ = _member_rows(cbid)
        if not any(r["pid"] == actor["pid"] for r in rows_):
            continue
        for r in rows_:
            seen.add(r["pid"])
            if r.get("show_family_ratings") and (p := people.get(r["pid"])):
                families.add(p["household"])
    for hid in families:
        seen |= {p["pid"] for p in people.household_members(hid)}
    return seen


def visible(actor: dict, rid: str) -> set[str]:
    from recipeagent.domain import recipes

    return visible_in_cookbooks(actor, recipes.cookbooks_of(rid))


def chips(actor: dict, ratings: dict[str, str], allowed: set[str], names: dict | None = None) -> list[dict]:
    """[{pid, name, value, you}] for the ratings the actor may see, actor first then by name."""
    names = names if names is not None else {}
    out = []
    for pid, value in ratings.items():
        if pid not in allowed:
            continue
        if pid not in names:
            p = people.get(pid)
            names[pid] = p["name"] if p else None
        if names[pid] is None:
            continue
        out.append({"pid": pid, "name": names[pid], "value": value, "you": pid == actor["pid"]})
    out.sort(key=lambda c: (not c["you"], c["name"].lower()))
    return out


def for_recipe(actor: dict, rid: str, n: int) -> list[dict]:
    allowed = visible(actor, rid)
    rs = {r["pid"]: r for r in rows(rid, n)}
    out = chips(actor, {p: r["value"] for p, r in rs.items()}, allowed)
    for c in out:
        by = rs[c["pid"]]["rated_by"]
        if by != c["pid"] and (p := people.get(by)):
            c["rated_by"] = p["name"]
    return out


def raters(actor: dict) -> list[dict]:
    """Who the actor can rate for: themselves and their household."""
    hh = people.household_members(actor["household"])
    out = [{"pid": p["pid"], "name": p["name"], "you": p["pid"] == actor["pid"]} for p in hh]
    out.sort(key=lambda c: (not c["you"], c["name"].lower()))
    return out


# ── account merge ───────────────────────────────────────────────────────────

def transfer(old_pid: str, new_pid: str) -> None:
    """A solo account merged into a family profile: its ratings become the profile's (the newer one wins)."""
    t = db.data()
    touched = set()
    for ref in t.query(f"PERSON#{old_pid}", "RATED#"):
        rid, n = ref["rid"], ref["n"]
        old = t.get(f"RECIPE#{rid}", _sk(n, old_pid))
        t.delete(f"RECIPE#{rid}", _sk(n, old_pid))
        t.delete(f"PERSON#{old_pid}", ref["sk"])
        if not old:
            continue
        cur = t.get(f"RECIPE#{rid}", _sk(n, new_pid))
        if not cur or cur["at"] < old["at"]:
            t.put({**old, "sk": _sk(n, new_pid), "pid": new_pid,
                   "rated_by": new_pid if old["rated_by"] == old_pid else old["rated_by"]})
            t.put({"pk": f"PERSON#{new_pid}", "sk": f"RATED#{rid}#V{n:04d}", "rid": rid, "n": n})
        touched.add(rid)
    for rid in touched:
        _sync_entries(rid)
