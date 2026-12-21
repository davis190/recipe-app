"""Public share links (SPEC §3.3): `/s/<token>`, unlisted, noindex, revocable. Nothing is public by default.

- The recipe's owner or an editor of a cookbook holding it can create one; the person who made it or the owner
  can revoke it. A link follows the main version unless it was made for a specific version.
- The public view is the recipe, the table and the creator credit — never ratings, people's names, feedback,
  preferences or which cookbooks hold it. A revoked link, or one whose recipe is gone, is a plain 404.
- The recipe card (a PNG or PDF to send to someone, card.py) carries exactly what a public link shows. Anyone
  who can see the recipe can make one — viewers too, since it's no more than they can read — and anyone with a
  live public link can make one of the shared version.

Items (data table):
  SHARE#<token>  META           rid, n (None = main), by, at, revoked?
  RECIPE#<rid>   SHARE#<token>  (reverse index: list and revoke)
"""

from __future__ import annotations

import logging
import secrets

from recipeagent import blobs, db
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


def _shared(token: str) -> tuple[dict, dict]:
    if not isinstance(token, str) or not 10 <= len(token) <= 64:
        raise NotFound("This link doesn't work any more.")
    s = db.data().get(f"SHARE#{token}", "META")
    m = recipes._meta(s["rid"]) if s and not s.get("revoked") else None
    if not m:
        raise NotFound("This link doesn't work any more.")
    return m, recipes.version(s["rid"], s["n"] or m["main"])


def public_source(m: dict) -> dict:
    """The creator credit and where it came from — no import details, no who-added-it."""
    src = m.get("source") or {}
    return {k: src.get(k) for k in ("kind", "url", "site", "platform", "creator", "posted_at")}


def view(token: str, *, scale: float = 1.0, system: str = "both") -> dict:
    """Anonymous: the shared recipe with nothing personal in it."""
    m, v = _shared(token)
    return {"title": m["title"], "image": recipes.image_url(m), "source": public_source(m),
            "view": render.view(v["doc"], scale=scale, system=system)}


# ── recipe cards ────────────────────────────────────────────────────────────

PHOTO_TIMEOUT_S = 4


def _photo(m: dict) -> bytes | None:
    """The recipe's picture: its stored cover, else the source page's image (SSRF-safe fetch). None if neither
    loads — a card without a photo beats no card."""
    try:
        if m.get("image_key"):
            return blobs.get(m["image_key"])[0]
        if m.get("image"):
            from recipeagent.ingest import fetch

            return fetch.fetch(m["image"], types=("image/",), accept="image/*",
                               timeout=PHOTO_TIMEOUT_S).body
    except Exception:
        logging.getLogger().info('{"event": "card_photo_unavailable"}')
    return None


def _card(m: dict, doc: dict) -> dict:
    return {"title": m["title"], "doc": doc, "source": public_source(m), "photo": _photo(m)}


def card_for(actor: dict, rid: str, n: int | None = None) -> dict:
    """What goes on a member's card: the version they're looking at, the credit and the photo."""
    m, _ = recipes.require(actor, rid)
    return _card(m, recipes.version(rid, int(n) if n else m["main"])["doc"])


def public_card(token: str) -> dict:
    m, v = _shared(token)
    return _card(m, v["doc"])

