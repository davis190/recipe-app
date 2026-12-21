"""Tags — categories and tags are one thing — and the built-in "cook next" list. Both are per cookbook (SPEC §7).

- At import (and when a recipe is added to another cookbook) the tagger picks 2–6 tags for that cookbook,
  reusing its existing tags; it may add a new tag only when nothing fits (at most 2 new per recipe, or 4 while
  the cookbook has fewer than 10 tags). New tags are marked `ai`. Tags in one cookbook never carry over to another.
- Editors add, remove, rename and merge tags; viewers see them. Renaming onto an existing name merges.
- Cook next is a manual order per cookbook (editors add/remove/reorder).

Items (data table):
  CB#<cbid>  TAG#<slug>    name, source (ai | person), by, at
  CB#<cbid>  ENTRY#<rid>   … tags: [slug], next: number | absent (position in cook next)
"""

from __future__ import annotations

import json
import logging
import os
import re

from recipeagent import db
from recipeagent.domain import cookbooks, ids
from recipeagent.domain.errors import Invalid, NotFound

log = logging.getLogger()
MAX_TAGS_PER_COOKBOOK = 300
MAX_TAGS_PER_RECIPE = 12
AI_MAX = 6
AI_MAX_NEW, AI_MAX_NEW_EARLY, EARLY = 2, 4, 10   # a young cookbook (< 10 tags) may grow its vocabulary faster
COOK_NEXT_MAX = 100


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    if not s:
        raise Invalid("A tag needs at least one letter or number.")
    return s


def clean(name) -> str:
    return " ".join(ids.name(name, what="Tag", max_len=40).lower().split())


def _entry(cbid: str, rid: str) -> dict:
    e = db.data().get(f"CB#{cbid}", f"ENTRY#{rid}")
    if not e:
        raise NotFound("Recipe not found.")
    return e


def _all(cbid: str) -> dict[str, dict]:
    return {t["slug"]: t for t in db.data().query(f"CB#{cbid}", "TAG#")}


def _put_tag(cbid: str, name: str, source: str, by: str) -> dict:
    t = {"pk": f"CB#{cbid}", "sk": f"TAG#{slug(name)}", "slug": slug(name), "name": name, "source": source,
         "by": by, "at": ids.now()}
    db.data().put(t)
    return t


def _ensure(cbid: str, names: list[str], source: str, by: str) -> list[str]:
    """Slugs for `names`, creating missing tags."""
    existing = _all(cbid)
    out = []
    for n in names:
        s = slug(n)
        if s == "cook-next":
            raise Invalid("“Cook next” is built in — use the Cook next button instead of a tag.")
        if s not in existing:
            if len(existing) >= MAX_TAGS_PER_COOKBOOK:
                raise Invalid(f"A cookbook can have at most {MAX_TAGS_PER_COOKBOOK} tags.")
            existing[s] = _put_tag(cbid, clean(n), source, by)
        if s not in out:
            out.append(s)
    return out


def public(t: dict, count: int | None = None) -> dict:
    out = {"slug": t["slug"], "name": t["name"], "source": t["source"]}
    return out | ({"count": count} if count is not None else {})


def names_for(cbid: str, slugs: list[str], catalog: dict | None = None) -> list[dict]:
    catalog = catalog if catalog is not None else _all(cbid)
    return [{"slug": s, "name": catalog[s]["name"]} for s in slugs if s in catalog]


# ── people edit tags ────────────────────────────────────────────────────────

def list_tags(actor: dict, cbid: str) -> list[dict]:
    cookbooks.require(actor, cbid, "viewer")
    counts: dict[str, int] = {}
    for e in db.data().query(f"CB#{cbid}", "ENTRY#"):
        for s in e.get("tags") or []:
            counts[s] = counts.get(s, 0) + 1
    tags = [public(t, counts.get(s, 0)) for s, t in _all(cbid).items()]
    return sorted(tags, key=lambda t: t["name"])


def create(actor: dict, cbid: str, name) -> dict:
    cookbooks.require(actor, cbid, "editor")
    s = _ensure(cbid, [clean(name)], "person", actor["pid"])[0]
    return public(_all(cbid)[s])


def set_tags(actor: dict, cbid: str, rid: str, names: list) -> list[dict]:
    """Replace a recipe's tags in one cookbook (editor+). Unknown names become new tags."""
    cookbooks.require(actor, cbid, "editor")
    if not isinstance(names, list) or len(names) > MAX_TAGS_PER_RECIPE:
        raise Invalid(f"Give up to {MAX_TAGS_PER_RECIPE} tags.")
    e = _entry(cbid, rid)
    e["tags"] = _ensure(cbid, [clean(n) for n in names], "person", actor["pid"])
    e["tagged_by"] = "person"
    db.data().put(e)
    return names_for(cbid, e["tags"])


def rename(actor: dict, cbid: str, old: str, new_name) -> dict:
    """Rename a tag; if the new name is another existing tag, merge into it."""
    cookbooks.require(actor, cbid, "editor")
    catalog = _all(cbid)
    if old not in catalog:
        raise NotFound("Tag not found.")
    name = clean(new_name)
    new = slug(name)
    t = db.data()
    if new == old:
        tag = {**catalog[old], "name": name}
        t.put(tag)
        return public(tag)
    target = catalog.get(new) or _put_tag(cbid, name, catalog[old]["source"], actor["pid"])
    for e in t.query(f"CB#{cbid}", "ENTRY#"):
        if old in (e.get("tags") or []):
            e["tags"] = list(dict.fromkeys(new if s == old else s for s in e["tags"]))
            t.put(e)
    t.delete(f"CB#{cbid}", f"TAG#{old}")
    return public(target)


def delete(actor: dict, cbid: str, s: str) -> None:
    cookbooks.require(actor, cbid, "editor")
    t = db.data()
    if not t.get(f"CB#{cbid}", f"TAG#{s}"):
        raise NotFound("Tag not found.")
    for e in t.query(f"CB#{cbid}", "ENTRY#"):
        if s in (e.get("tags") or []):
            e["tags"] = [x for x in e["tags"] if x != s]
            t.put(e)
    t.delete(f"CB#{cbid}", f"TAG#{s}")


def drop_cookbook(cbid: str) -> None:
    t = db.data()
    for tag in t.query(f"CB#{cbid}", "TAG#"):
        t.delete(f"CB#{cbid}", tag["sk"])


# ── cook next ───────────────────────────────────────────────────────────────

def set_cook_next(actor: dict, cbid: str, rid: str, on: bool) -> bool:
    cookbooks.require(actor, cbid, "editor")
    t = db.data()
    e = _entry(cbid, rid)
    if on and e.get("next") is None:
        queued = [x["next"] for x in t.query(f"CB#{cbid}", "ENTRY#") if x.get("next") is not None]
        if len(queued) >= COOK_NEXT_MAX:
            raise Invalid(f"Cook next holds at most {COOK_NEXT_MAX} recipes.")
        e["next"] = max(queued, default=0) + 1
        t.put(e)
    elif not on and e.get("next") is not None:
        e.pop("next")
        t.put(e)
    return on


def reorder(actor: dict, cbid: str, order: list) -> None:
    """Set the cook-next order; recipes not listed keep their place after the listed ones."""
    cookbooks.require(actor, cbid, "editor")
    if not isinstance(order, list) or len(order) > COOK_NEXT_MAX:
        raise Invalid("order must be a list of recipe ids.")
    t = db.data()
    queued = sorted((e for e in t.query(f"CB#{cbid}", "ENTRY#") if e.get("next") is not None),
                    key=lambda e: e["next"])
    by_rid = {e["rid"]: e for e in queued}
    ranked = [by_rid[r] for r in dict.fromkeys(order) if r in by_rid]
    ranked += [e for e in queued if e not in ranked]
    for i, e in enumerate(ranked, 1):
        if e["next"] != i:
            e["next"] = i
            t.put(e)


# ── the tagger ──────────────────────────────────────────────────────────────

TAGGER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["tags"],
    "properties": {"tags": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["name", "existing", "reason"],
        "properties": {"name": {"type": "string"}, "existing": {"type": "boolean"}, "reason": {"type": "string"}}}}},
}


def _describe(doc: dict, source: dict) -> str:
    lines = [f"Title: {doc['title']}"]
    if source.get("site") or source.get("platform"):
        lines.append(f"Source: {source.get('site') or source.get('platform')}")
    if doc.get("summary"):
        lines.append(f"Summary: {doc['summary'][:500]}")
    t = doc.get("times") or {}
    if (t.get("total") or {}).get("min"):
        lines.append(f"Total time: {t['total']['min']} min")
    if (doc.get("servings") or {}).get("value"):
        lines.append(f"Servings: {doc['servings']['value']:g}")
    lines.append("Ingredients: " + "; ".join(i["item"] for i in doc.get("ingredients") or []))
    lines.append("Steps: " + " | ".join(s.get("action") or s.get("detail", "")[:80] for s in doc.get("steps") or []))
    if doc.get("equipment"):
        lines.append("Equipment: " + ", ".join(e["name"] for e in doc["equipment"]))
    return "\n".join(lines)


def choose(existing: dict[str, dict], picks: list[dict]) -> list[tuple[str, bool]]:
    """Apply the tagger's rules to its picks → [(name, is_new)]: existing tags first-class, few new, ≤ 6 total."""
    out, seen, new = [], set(), 0
    max_new = AI_MAX_NEW_EARLY if len(existing) < EARLY else AI_MAX_NEW
    for p in picks:
        try:
            name = clean(p.get("name"))
            s = slug(name)
        except Invalid:
            continue
        if s in seen or s == "cook-next":
            continue
        if s in existing:
            out.append((existing[s]["name"], False))
        elif new < max_new and (p.get("reason") or "").strip():
            out.append((name, True))
            new += 1
        else:
            continue
        seen.add(s)
        if len(out) == AI_MAX:
            break
    return out


def autotag(rid: str, cbid: str, pid: str) -> list[str]:
    """Run the tagger for one recipe in one cookbook. Best effort: failures leave the recipe untagged."""
    from recipeagent import llm, usage
    from recipeagent.domain import recipes

    t = db.data()
    e = t.get(f"CB#{cbid}", f"ENTRY#{rid}")
    m = t.get(f"RECIPE#{rid}", "META")
    if not e or not m or e.get("tagged_by") == "person" or not usage.can_spend(pid):
        return []
    doc = recipes.version(rid, m["main"])["doc"]
    existing = _all(cbid)
    vocab = "\n".join(f"- {x['name']}" for x in sorted(existing.values(), key=lambda x: x["name"])) or "(none yet)"
    content = [{"type": "text", "text": f"<existing_tags>\n{vocab}\n</existing_tags>\n\n<recipe>\n"
                                        f"{_describe(doc, m.get('source') or {})}\n</recipe>"}]
    try:
        res = llm.structured("tagger", llm.prompt("tag"), content, TAGGER_SCHEMA, pid=pid)
    except llm.ModelError:
        log.warning(json.dumps({"event": "autotag_failed", "rid": rid}))
        return []
    usage.record(pid, usd=res.cost_usd)
    picked = choose(existing, res.data.get("tags") or [] if isinstance(res.data, dict) else [])
    slugs = _ensure(cbid, [n for n, is_new in picked if not is_new], "ai", "ai")
    slugs += [s for s in _ensure(cbid, [n for n, is_new in picked if is_new], "ai", "ai") if s not in slugs]
    e = t.get(f"CB#{cbid}", f"ENTRY#{rid}")      # re-read: a person may have edited meanwhile
    if not e or e.get("tagged_by") == "person":
        return []
    e["tags"] = list(dict.fromkeys([*(e.get("tags") or []), *slugs]))[:MAX_TAGS_PER_RECIPE]
    e["tagged_by"] = "ai"
    t.put(e)
    log.info(json.dumps({"event": "autotag", "rid": rid, "tags": len(slugs),
                         "new": sum(1 for _, n in picked if n), "model": res.model}))
    return slugs


def queue_autotag(rid: str, cbid: str, pid: str) -> None:
    """Tag in the import worker (it has Bedrock access), or inline locally and in tests."""
    from recipeagent.settings import get_settings

    if not get_settings().is_aws:
        autotag(rid, cbid, pid)
        return
    import boto3

    boto3.client("lambda").invoke(FunctionName=os.environ["IMPORT_WORKER"], InvocationType="Event",
                                  Payload=json.dumps({"autotag": {"rid": rid, "cbid": cbid, "pid": pid}}).encode())
