"""Recipes: one entity, linked into one or more cookbooks (SPEC §2, §7).

- Visibility: anyone who is a member of *any* cookbook holding the recipe can see it.
- The recipe **owner** (who imported it) is the only one who can create/accept variations and pick main
  (variations.py) and delete it everywhere. Editors of a cookbook holding it can make *corrections* (edit in place, recorded in
  revision history) and add/remove it in cookbooks they edit.
- Version 1 is the faithful import; `main` points at the version shown by default.

Items (data table):
  RECIPE#<rid>  META            title, owner, main, versions, pinned?, source, image, created_at, revision, deleted?
  RECIPE#<rid>  V#<nnnn>        doc (schema.normalize output), kind (import | variation), created_by, created_at,
                                revision, history[] — variations add based_on, summary, changes (variations.py)
  RECIPE#<rid>  CB#<cbid>       (reverse index: cookbooks holding the recipe)
  CB#<cbid>     ENTRY#<rid>     title, image, source summary, total_min, fp (ingredient words), added_by, at — plus tags,
                                next (tags.py) and ratings (ratings.py): everything listings and search need
  SRC#<url key> RECIPE#<rid>    (duplicate detection by source URL)
"""

from __future__ import annotations

import hashlib
from urllib.parse import urlsplit, urlunsplit

from recipeagent import blobs, db
from recipeagent.domain import access, cookbooks, dedupe, ids, schema, table
from recipeagent.domain.errors import Conflict, Forbidden, Invalid, NotFound

CORRECTABLE = {"title", "servings", "times.prep", "times.cook", "times.total", "ingredient.qty",
               "ingredient.item", "ingredient.unit", "ingredient.note", "ingredient.aisle", "review.dismiss"}


def _meta(rid: str) -> dict | None:
    m = db.data().get(f"RECIPE#{rid}", "META")
    return m if m and not m.get("deleted") else None


def cookbooks_of(rid: str) -> list[str]:
    return [r["cbid"] for r in db.data().query(f"RECIPE#{rid}", "CB#")]


def role_for(actor: dict, rid: str) -> str | None:
    """Best role the actor has in any cookbook holding the recipe (None = can't see it)."""
    best = None
    for cbid in cookbooks_of(rid):
        r = cookbooks.role_of(cbid, actor["pid"])
        if r and (best is None or access.RANK[r] > access.RANK[best]):
            best = r
    return best


def require(actor: dict, rid: str, needed: str = "viewer") -> tuple[dict, str]:
    m = _meta(rid)
    role = role_for(actor, rid) if m else None
    access.require(role, needed)
    return m, role


def source_key(url: str) -> str:
    """Normalized URL for duplicate detection: lowercase host, no fragment/query tracking, no trailing slash."""
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower().removeprefix("www.")
    path = p.path.rstrip("/") or "/"
    return hashlib.sha256(urlunsplit(("https", host, path, "", "")).encode()).hexdigest()[:32]


def find_by_source(actor: dict, url: str) -> list[dict]:
    """Recipes from the same URL that the actor can see."""
    out = []
    for r in db.data().query(f"SRC#{source_key(url)}", "RECIPE#"):
        if (m := _meta(r["rid"])) and role_for(actor, m["rid"]):
            out.append(summary(m))
    return out


def image_url(row: dict) -> str | None:
    """A recipe's picture: its stored cover (signed URL) or the source page's own image."""
    return blobs.url(row.get("image_key")) or row.get("image")


def summary(m: dict) -> dict:
    return {"rid": m["rid"], "title": m["title"], "image": image_url(m), "source": m.get("source") or {},
            "total_min": m.get("total_min")}


def index_fields(doc: dict) -> dict:
    """Ingredient words: what search matches on and what dedupe compares."""
    return {"fp": dedupe.fingerprint(doc)}


def attach_media(rid: str, keys: list[dict], cover: str | None) -> None:
    """Record the source media kept with a recipe (media/<rid>/…) and its cover image."""
    t = db.data()
    m = t.get(f"RECIPE#{rid}", "META")
    m["media"] = keys
    if cover:
        m["image_key"] = cover
    t.put(m)
    for cbid in cookbooks_of(rid):
        if e := t.get(f"CB#{cbid}", f"ENTRY#{rid}"):
            t.put({**e, "image_key": cover or e.get("image_key")})


def create(actor: dict, cbid: str, doc: dict, source: dict) -> dict:
    """Save an imported recipe as version 1 in `cbid` (editor+)."""
    cookbooks.require(actor, cbid, "editor")
    t = db.data()
    rid = ids.new_id("r")
    now = ids.now()
    m = {"pk": f"RECIPE#{rid}", "sk": "META", "rid": rid, "title": doc["title"], "owner": actor["pid"], "main": 1,
         "versions": 1, "source": source, "image": source.get("image"), "total_min": doc["times"]["total"]["min"],
         "created_at": now, "revision": 1, **index_fields(doc)}
    t.put_new(m)
    t.put({"pk": f"RECIPE#{rid}", "sk": "V#0001", "n": 1, "kind": "import", "doc": doc, "created_by": actor["pid"],
           "created_at": now, "revision": 1, "history": []})
    _link(rid, cbid, actor["pid"], m)
    if source.get("url"):
        t.put({"pk": f"SRC#{source_key(source['url'])}", "sk": f"RECIPE#{rid}", "rid": rid})
    return m


def _link(rid: str, cbid: str, pid: str, m: dict) -> None:
    from recipeagent.domain import ratings

    t = db.data()
    t.put({"pk": f"CB#{cbid}", "sk": f"ENTRY#{rid}", "rid": rid, "title": m["title"], "image": m.get("image"),
           "image_key": m.get("image_key"), "source": m.get("source") or {}, "total_min": m.get("total_min"),
           "fp": m.get("fp") or [], "tags": [],
           "ratings": ratings.main_map(rid, m["main"]), "added_by": pid, "at": ids.now()})
    t.put({"pk": f"RECIPE#{rid}", "sk": f"CB#{cbid}", "cbid": cbid})
    from recipeagent.domain import cooked

    cooked._sync_entries(rid)


def list_in(actor: dict, cbid: str, q: dict | None = None) -> list[dict]:
    """A cookbook's recipes, newest first (or filtered/searched: see search.py)."""
    from recipeagent.domain import search

    return search.search(actor, q or {}, only_cbid=cbid)


def version(rid: str, n: int) -> dict:
    v = db.data().get(f"RECIPE#{rid}", f"V#{n:04d}")
    if not v:
        raise NotFound("Version not found.")
    return v


def get(actor: dict, rid: str, n: int | None = None) -> dict:
    """The recipe at version `n` (default: main) as the actor may see it."""
    from recipeagent.domain import preferences, ratings, tags

    m, role = require(actor, rid)
    v = version(rid, int(n) if n else m["main"])
    mine = {c["cbid"]: c for c in cookbooks.list_for(actor["pid"])}
    in_cbs = []
    holding = cookbooks_of(rid)
    for c in holding:
        if c in mine:
            e = db.data().get(f"CB#{c}", f"ENTRY#{rid}") or {}
            in_cbs.append({"cbid": c, "name": mine[c]["name"], "role": mine[c]["role"],
                           "tags": tags.names_for(c, e.get("tags") or []), "cook_next": e.get("next") is not None})
    similar = [s for s in m.get("similar") or [] if (sm := _meta(s["rid"])) and role_for(actor, sm["rid"])]
    meta = {k: m.get(k) for k in ("title", "owner", "main", "versions", "source", "created_at", "pinned")}
    meta["image"] = image_url(m)
    meta["media"] = [{"type": x["type"], "url": blobs.url(x["key"])} for x in m.get("media") or []]
    return {"rid": rid, "meta": meta,
            "doc": v["doc"], "version": {"n": v["n"], "kind": v["kind"], "revision": v["revision"],
                                         "main": v["n"] == m["main"], "summary": v.get("summary"),
                                         "based_on": v.get("based_on"), "changes": v.get("changes") or []},
            "role": role, "is_owner": m["owner"] == actor["pid"], "cookbooks": in_cbs,
            "other_cookbooks": len(holding) - len(in_cbs),      # a count only: holding cookbooks the caller isn't in
            "ratings": ratings.for_recipe(actor, rid, v["n"]), "raters": ratings.raters(actor), "similar": similar,
            "house": preferences.conflicts(actor, rid, v["doc"], v.get("prefs_addressed"))}


def add_to_cookbook(actor: dict, rid: str, cbid: str) -> None:
    m, _ = require(actor, rid, "viewer")
    cookbooks.require(actor, cbid, "editor")
    if cbid in cookbooks_of(rid):
        raise Invalid("It's already in that cookbook.")
    _link(rid, cbid, actor["pid"], m)
    from recipeagent.domain import tags

    tags.queue_autotag(rid, cbid, actor["pid"])          # tags are per cookbook: tag it afresh for this one


def remove_from_cookbook(actor: dict, rid: str, cbid: str) -> bool:
    """Unlink from one cookbook (editor of that cookbook). Returns True if that deleted the recipe."""
    if not _meta(rid) or cbid not in cookbooks_of(rid):
        raise NotFound("Recipe not found.")
    cookbooks.require(actor, cbid, "editor")
    t = db.data()
    t.delete(f"CB#{cbid}", f"ENTRY#{rid}")
    t.delete(f"RECIPE#{rid}", f"CB#{cbid}")
    if not cookbooks_of(rid):
        _tombstone(rid)
        return True
    return False


def delete(actor: dict, rid: str) -> None:
    """Owner deletes the recipe everywhere."""
    m, _ = require(actor, rid)
    if m["owner"] != actor["pid"]:
        raise Forbidden("Only the person who added this recipe can delete it everywhere.")
    t = db.data()
    for cbid in cookbooks_of(rid):
        t.delete(f"CB#{cbid}", f"ENTRY#{rid}")
        t.delete(f"RECIPE#{rid}", f"CB#{cbid}")
    _tombstone(rid)


def _tombstone(rid: str) -> None:
    t = db.data()
    m = t.get(f"RECIPE#{rid}", "META")
    if m:
        if (m.get("source") or {}).get("url"):
            t.delete(f"SRC#{source_key(m['source']['url'])}", f"RECIPE#{rid}")
        t.put({**m, "deleted": True, "deleted_at": ids.now()})
        blobs.delete_prefix(f"media/{rid}/")


def remove_cookbook_entries(cbid: str) -> None:
    """Cookbook deleted: unlink its recipes; any recipe left in no cookbook is deleted."""
    from recipeagent.domain import tags

    t = db.data()
    tags.drop_cookbook(cbid)
    for e in t.query(f"CB#{cbid}", "ENTRY#"):
        t.delete(f"CB#{cbid}", e["sk"])
        t.delete(f"RECIPE#{e['rid']}", f"CB#{cbid}")
        if not cookbooks_of(e["rid"]):
            _tombstone(e["rid"])


# ── corrections (edit in place, recorded) ───────────────────────────────────

def correct(actor: dict, rid: str, change: dict, expected_revision: int) -> dict:
    """Fix an extraction mistake on the main version. Editors of any cookbook holding the recipe may do this.

    change = {"field": one of CORRECTABLE, "id": ingredient id (for ingredient.*) | review index, "value": …}
    """
    m, role = require(actor, rid, "viewer")
    if role == "viewer" and m["owner"] != actor["pid"]:
        raise Forbidden("Viewers can't edit recipes. Leave feedback instead.")
    field = change.get("field")
    if field not in CORRECTABLE:
        raise Invalid("That field can't be edited.")
    v = version(rid, m["main"])
    if v["revision"] != expected_revision:
        raise Conflict("Someone else just changed this recipe. Reload and try again.")
    doc = v["doc"]
    value = change.get("value")
    old = _apply(doc, field, change.get("id"), value)
    v["history"] = [*v["history"], {"field": field, "id": change.get("id"), "old": old, "new": value,
                                    "by": actor["pid"], "at": ids.now()}][-200:]
    v["revision"] += 1
    doc["table_issues"] = table.layout(doc)["issues"]
    try:
        db.data().put_if_revision(v, expected_revision)
    except db.Conflict:
        raise Conflict("Someone else just changed this recipe. Reload and try again.") from None
    if field == "title":
        _retitle(rid, doc["title"])
    if field.startswith("times"):
        m["total_min"] = doc["times"]["total"]["min"]
        db.data().put(m)
        _refresh_entries(rid, {"total_min": m["total_min"]})
    if field == "ingredient.item":
        m.update(index_fields(doc))
        db.data().put(m)
        _refresh_entries(rid, index_fields(doc))
    return v


def _refresh_entries(rid: str, fields: dict) -> None:
    t = db.data()
    for cbid in cookbooks_of(rid):
        if e := t.get(f"CB#{cbid}", f"ENTRY#{rid}"):
            t.put({**e, **fields})


def set_similar(rid: str, similar: list[dict]) -> None:
    t = db.data()
    if similar and (m := t.get(f"RECIPE#{rid}", "META")):
        t.put({**m, "similar": similar})


def transfer_owner(old_pid: str, new_pid: str) -> None:
    """Account merge: recipes the old account owned (they're in cookbooks the new one now holds) change owner."""
    t = db.data()
    for cb in cookbooks.list_for(new_pid):
        for e in t.query(f"CB#{cb['cbid']}", "ENTRY#"):
            m = t.get(f"RECIPE#{e['rid']}", "META")
            if m and m["owner"] == old_pid:
                t.put({**m, "owner": new_pid})


def _num(value, what: str) -> float:
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise Invalid(f"{what} must be a number.") from None
    if not 0 < x < 100_000:
        raise Invalid(f"{what} is out of range.")
    return x


def _resolve(doc: dict, field: str) -> None:
    doc["review"] = [r for r in doc["review"] if r["field"] != field and not r["field"].startswith(field + ".")]


def _apply(doc: dict, field: str, target, value):
    if field == "title":
        old, doc["title"] = doc["title"], ids.name(value, what="Title", max_len=200)
        return old
    if field == "servings":
        old = doc["servings"].get("value")
        doc["servings"] = {"value": _num(value, "Servings"), "prov": "stated", "evidence": "corrected by hand"}
        _resolve(doc, "servings")
        return old
    if field.startswith("times."):
        k = field.split(".")[1]
        old = doc["times"][k].get("min")
        doc["times"][k] = {"min": round(_num(value, "Minutes")), "max": None, "prov": "stated",
                           "evidence": "corrected by hand"}
        _resolve(doc, field)
        return old
    if field == "review.dismiss":
        try:
            old = doc["review"].pop(int(target))
        except (TypeError, ValueError, IndexError):
            raise NotFound("That review item is gone.") from None
        return old
    ing = next((i for i in doc["ingredients"] if i["id"] == target), None)
    if not ing:
        raise NotFound("Ingredient not found.")
    key = field.split(".")[1]
    old = ing.get(key)
    if key == "aisle":                                 # grocery grouping: not part of the source's text
        if value not in schema.AISLES:
            raise Invalid("Pick one of the store sections.")
        ing["aisle"] = value
        return old
    if key == "qty":
        ing["qty"], ing["qty_max"], ing["amount"] = _num(value, "Amount"), None, "stated"
    elif key == "unit":
        ing["unit"] = (str(value).strip() or None) if value is not None else None
    elif key == "item":
        ing["item"] = ids.name(value, what="Ingredient", max_len=200)
    else:
        ing["note"] = (str(value).strip()[:200] or None) if value else None
    ing["prov"] = "stated"
    ing["metric"] = schema._metric({}, ing, "") if key in ("qty", "unit", "item") else ing.get("metric")
    _resolve(doc, f"ingredients.{target}")
    return old


def _retitle(rid: str, title: str) -> None:
    t = db.data()
    m = t.get(f"RECIPE#{rid}", "META")
    m["title"] = title
    t.put(m)
    for cbid in cookbooks_of(rid):
        if e := t.get(f"CB#{cbid}", f"ENTRY#{rid}"):
            t.put({**e, "title": title})

