"""Public share links (SPEC §3.3): `/s/<token>`, unlisted, noindex, revocable. Nothing is public by default.

- The recipe's owner or an editor of a cookbook holding it can create one; the person who made it or the owner
  can revoke it. A link follows the main version unless it was made for a specific version.
- The public view is the recipe, the table and the creator credit — never ratings, people's names, feedback,
  preferences or which cookbooks hold it. A revoked link, or one whose recipe is gone, is a plain 404.

Items (data table):
  SHARE#<token>  META           rid, n (None = main), by, at, revoked?
  RECIPE#<rid>   SHARE#<token>  (reverse index: list and revoke)
"""

from __future__ import annotations

import secrets

from recipeagent import db
from recipeagent.domain import ids, recipes, render
from recipeagent.domain.errors import Forbidden, Invalid, NotFound

MAX_PER_RECIPE = 10


def _can_share(actor: dict, rid: str) -> dict:
    m, role = recipes.require(actor, rid, "viewer")
    if role == "viewer" and m["owner"] != actor["pid"]:
        raise Forbidden("Only editors can make a public link. Ask the person who added it.")
    return m


def create(actor: dict, rid: str, n: int | None = None) -> dict:
    _can_share(actor, rid)
    if n is not None:
        recipes.version(rid, int(n))
    live = [s for s in db.data().query(f"RECIPE#{rid}", "SHARE#") if not s.get("revoked")]
    if len(live) >= MAX_PER_RECIPE:
        raise Invalid(f"A recipe can have up to {MAX_PER_RECIPE} public links. Revoke one first.")
    token = secrets.token_urlsafe(16)
    row = {"token": token, "rid": rid, "n": int(n) if n is not None else None, "by": actor["pid"], "at": ids.now()}
    db.data().put_new({"pk": f"SHARE#{token}", "sk": "META", **row})
    db.data().put({"pk": f"RECIPE#{rid}", "sk": f"SHARE#{token}", **row})
    return public_row(row)


def public_row(r: dict) -> dict:
    return {"token": r["token"], "n": r.get("n"), "at": r["at"], "path": f"/s/{r['token']}"}


def list_for(actor: dict, rid: str) -> list[dict]:
    """Live links on the recipe, for people who may share it (viewers see none)."""
    try:
        m = _can_share(actor, rid)
    except Forbidden:
        return []
    rows = [r for r in db.data().query(f"RECIPE#{rid}", "SHARE#") if not r.get("revoked")]
    return [public_row(r) | {"yours": r["by"] == actor["pid"] or m["owner"] == actor["pid"]}
            for r in sorted(rows, key=lambda x: x["at"])]


def revoke(actor: dict, rid: str, token: str) -> None:
    m, _ = recipes.require(actor, rid, "viewer")
    r = db.data().get(f"RECIPE#{rid}", f"SHARE#{token}")
    if not r or r.get("revoked"):
        raise NotFound("That link is already gone.")
    if actor["pid"] not in (r["by"], m["owner"]):
        raise Forbidden("Only the person who made the link, or the recipe's owner, can revoke it.")
    now = ids.now()
    db.data().put({**r, "revoked": True, "revoked_at": now})
    db.data().put({**db.data().get(f"SHARE#{token}", "META"), "revoked": True, "revoked_at": now})


def view(token: str, *, scale: float = 1.0, system: str = "both") -> dict:
    """Anonymous: the shared recipe with nothing personal in it."""
    if not isinstance(token, str) or not 10 <= len(token) <= 64:
        raise NotFound("This link doesn't work any more.")
    s = db.data().get(f"SHARE#{token}", "META")
    m = recipes._meta(s["rid"]) if s and not s.get("revoked") else None
    if not m:
        raise NotFound("This link doesn't work any more.")
    v = recipes.version(s["rid"], s["n"] or m["main"])
    src = m.get("source") or {}
    source = {k: src.get(k) for k in ("kind", "url", "site", "platform", "creator", "posted_at")}
    return {"title": m["title"], "image": recipes.image_url(m), "source": source,
            "view": render.view(v["doc"], scale=scale, system=system)}

