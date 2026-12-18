"""Search and filters over the recipes a person can see (SPEC §3.2 library).

Runs over cookbook entries (one query per cookbook the caller belongs to), which carry what's needed: title,
source, tags, cook-next position, main-version ratings and `fp` (ingredient words). Every word of the query
must match somewhere (title, tags, ingredients, creator, site); results rank title > tag > ingredient > source.
Rating filters only see ratings the caller may see. At family scale (hundreds of recipes) this is milliseconds.
Semantic search ("something quick with chicken thighs") arrives with the assistant (S3 Vectors) — DECISIONS.
"""

from __future__ import annotations

from recipeagent import db
from recipeagent.domain import cookbooks, cooked, dedupe, people, ratings, recipes, tags
from recipeagent.domain.errors import Invalid

MAX_RESULTS = 200


def _filters(q: dict) -> dict:
    f = {"q": (q.get("q") or "").strip()[:200], "tag": q.get("tag") or None, "cook_next": q.get("cook_next") in
         ("1", "true", True), "creator": (q.get("creator") or "").strip().lower() or None,
         "platform": q.get("platform") or None, "rated": None, "max_min": None,
         "cooked": q.get("cooked") if q.get("cooked") in ("yes", "no") else None}
    if q.get("max_min"):
        try:
            f["max_min"] = int(q["max_min"])
        except ValueError:
            raise Invalid("max_min must be minutes.") from None
    if q.get("rated"):            # "<pid|any>:<value>[,<value>…]", e.g. "any:awesome,good"
        who, _, vals = str(q["rated"]).partition(":")
        values = {v for v in vals.split(",") if v in ratings.VALUES}
        if not who or not values:
            raise Invalid("rated must look like any:awesome or <person>:good,awesome.")
        f["rated"] = (who, values)
    return f


def _score(e: dict, words: list[str], tag_names: list[str]) -> int:
    if not words:
        return 1
    title = set(dedupe.words(e["title"]))
    tagw = {w for n in tag_names for w in dedupe.words(n)}
    terms = set(e.get("fp") or [])
    src = e.get("source") or {}
    creator = src.get("creator") or {}
    srcw = set(dedupe.words(" ".join(filter(None, (creator.get("name"), creator.get("handle"), src.get("site"),
                                                    src.get("platform"))))))
    pool = title | tagw | terms | srcw
    total = 0
    for w in words:
        if w in title:
            total += 3
        elif w in tagw:
            total += 2
        elif w in terms or w in srcw or any(t.startswith(w) for t in pool):
            total += 1
        else:
            return 0
    return total


def search(actor: dict, q: dict, only_cbid: str | None = None) -> list[dict]:
    f = _filters(q)
    mine = cookbooks.list_for(actor["pid"])
    if only_cbid:
        cookbooks.require(actor, only_cbid, "viewer")
        mine = [c for c in mine if c["cbid"] == only_cbid]
    words = dedupe.words(f["q"])
    hits: dict[str, dict] = {}
    names: dict = {}
    allowed_cache: dict = {}
    household = {p["pid"] for p in people.household_members(actor["household"])}
    for cb in mine:
        cbid = cb["cbid"]
        catalog = {t["slug"]: t for t in db.data().query(f"CB#{cbid}", "TAG#")}
        allowed = allowed_cache.setdefault(cbid, ratings.visible_in_cookbooks(actor, [cbid]))
        for e in db.data().query(f"CB#{cbid}", "ENTRY#"):
            tlist = tags.names_for(cbid, e.get("tags") or [], catalog)
            if f["tag"] and f["tag"] not in (e.get("tags") or []):
                continue
            if f["cook_next"] and e.get("next") is None:
                continue
            if f["max_min"] and not (e.get("total_min") and e["total_min"] <= f["max_min"]):
                continue
            src = e.get("source") or {}
            if f["platform"] and src.get("platform") != f["platform"]:
                continue
            if f["creator"]:
                c = src.get("creator") or {}
                if f["creator"] not in f"{c.get('name') or ''} {c.get('handle') or ''}".lower():
                    continue
            made = cooked.cooked_before(actor, e, household)
            if f["cooked"] and made != (f["cooked"] == "yes"):
                continue
            chips = ratings.chips(actor, e.get("ratings") or {}, allowed, names)
            if f["rated"]:
                who, values = f["rated"]
                if not any(c["value"] in values and (who == "any" or c["pid"] == who) for c in chips):
                    continue
            score = _score(e, words, [t["name"] for t in tlist])
            if not score:
                continue
            rid = e["rid"]
            h = hits.get(rid)
            if not h:
                h = hits[rid] = {"rid": rid, "title": e["title"], "image": recipes.image_url(e), "source": src,
                                 "total_min": e.get("total_min"), "ratings": chips, "cooked": made,
                                 "cookbooks": [], "score": 0,
                                 "at": e.get("at", "")}
            h["score"] = max(h["score"], score)
            h["cookbooks"].append({"cbid": cbid, "name": cb["name"], "tags": tlist, "next": e.get("next")})
    out = sorted(hits.values(), key=lambda h: h["at"], reverse=True)       # newest first …
    out.sort(key=lambda h: -h["score"])                                     # … within each score
    for h in out:
        h.pop("score")
    return out[:MAX_RESULTS]


def cook_next(actor: dict, cbid: str) -> list[dict]:
    rows = search(actor, {"cook_next": True}, only_cbid=cbid)
    return sorted(rows, key=lambda h: h["cookbooks"][0]["next"])


def find_similar(actor: dict, title: str, fp: list[str], exclude: str) -> list[dict]:
    """Recipes the actor can see that look like the same dish (excluding `exclude`)."""
    seen, out = set(), []
    for cb in cookbooks.list_for(actor["pid"]):
        for e in db.data().query(f"CB#{cb['cbid']}", "ENTRY#"):
            if e["rid"] in seen or e["rid"] == exclude:
                continue
            seen.add(e["rid"])
            if dedupe.similar(title, fp, e["title"], e.get("fp") or []):
                out.append({"rid": e["rid"], "title": e["title"]})
    return out[:5]
