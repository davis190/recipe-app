"""Web API (HTTP API, Cognito JWT authorizer). The caller is always the verified token's login — never a parameter.

Routes (all under /api):
  GET    /me                                   person, household, pending household invites
  PATCH  /me                                   {name}
  GET    /cookbooks                            POST /cookbooks {name}
  GET    /cookbooks/{cb}                       members (+ pending invites for the owner)
  PATCH  /cookbooks/{cb} {name}                DELETE /cookbooks/{cb}
  POST   /cookbooks/{cb}/members               {email, role, show_family_ratings}
  PATCH  /cookbooks/{cb}/members/{pid}         {role?, show_family_ratings?}
  DELETE /cookbooks/{cb}/members/{pid}         remove / leave
  DELETE /cookbooks/{cb}/invites/{email}
  POST   /household/members {name}             PATCH /household/members/{pid} {name}
  DELETE /household/members/{pid}
  POST   /household/members/{pid}/login {email}     DELETE /household/members/{pid}/login
  POST   /household/invites/{pid}/accept       POST /household/invites/{pid}/decline
  GET    /cookbooks/{cb}/recipes?q=&tag=&cook_next=&rated=&cooked=yes|no&max_min=&creator=&platform=   (search.py)
  GET    /search?…same filters                 across every cookbook the caller is in
  GET    /cookbooks/{cb}/tags                  POST /cookbooks/{cb}/tags {name}
  PATCH  /cookbooks/{cb}/tags/{slug} {name}    rename (merges into an existing name)   DELETE …/tags/{slug}
  PUT    /cookbooks/{cb}/recipes/{rid}/tags {tags: [name]}
  PUT    /cookbooks/{cb}/recipes/{rid}/cook-next {on}
  GET    /cookbooks/{cb}/cook-next             PUT /cookbooks/{cb}/cook-next {order: [rid]}
  PUT    /recipes/{rid}/ratings/{pid} {value: awesome|good|meh|bad|null, version?}
  POST   /uploads {files: [{name, type, size}]}  → presigned S3 POSTs (photos ≤ 10, or one PDF, or one video)
  POST   /imports {cbid, url | text | uploads, force?}   GET /imports/{job}   (runs in the import worker)
  GET    /recipes/{rid}?v=&scale=&units=       view (version v, default main) at a scale and unit system
                                               (both | us | metric), with versions, feedback, suggestions, house
  PUT    /recipes/{rid}/main {n}               owner: make version n main (pin)
  POST   /recipes/{rid}/feedback {text, version?, draft?}    (the owner's own feedback drafts a variation)
  POST   /recipes/{rid}/feedback/{fb}/preference {scope: household | me | <pid> | no}
  POST   /recipes/{rid}/proposals {fbid | prefid}   GET /recipes/{rid}/proposals/{pv}   (owner)
  POST   /recipes/{rid}/proposals/{pv}/accept {skip: [i]}   POST …/discard
  POST   /recipes/{rid}/house/{pf}/dismiss     "not for this recipe"
  GET    /preferences                          POST /preferences {statement, items, scope}   DELETE /preferences/{pf}
  GET    /inbox                                feedback on your recipes from other people
  POST   /recipes/{rid}/cooked {cooked, day?, note?}   DELETE /recipes/{rid}/cooked/{ck}   (cooked.py)
  GET    /recipes/{rid}/grocery?v=&scale=&units=   PUT …/grocery {key, on}   DELETE …/grocery ("new trip")
  GET    /recipes/{rid}/shares                 POST /recipes/{rid}/shares {version?}   DELETE …/shares/{token}
  GET    /public/shares/{token}?scale=&units=  NO AUTH — the shared recipe, nothing personal (shares.py)
  GET    /recipes/{rid}/card?format=png|pdf&v=&scale=&units=&layout=table|list   the recipe card file (card.py)
  GET    /public/shares/{token}/card?format=…&scale=&units=&layout=              NO AUTH — the same, shared version
  POST   /recipes/{rid}/nutrition {version?}   estimate again (healthagent; linked people only — nutrition.py)
  POST   /recipes/{rid}/log-meal {servings, version?, request_id?}   POST /recipes/{rid}/save-meal {version?, request_id?}
                                               pending proposals the person confirms in healthagent
  POST   /me/health                            check the healthagent link again
  GET    /shop                                 online grocery cart: available, linked, store (shopping.py)
  POST   /shop/connect → {url}                 POST /shop/finish {code, state}   DELETE /shop  (unlink)
  GET    /shop/stores?zip=                     PUT /shop/store {id}
  POST   /recipes/{rid}/shop?v=&scale=&units=  products for the grocery list's unchecked items, with picks
  POST   /shop/cart {items: [{key, upc, quantity, description?, size?}]}   add to the store cart (pickup)
  PATCH  /recipes/{rid} {field, id?, value, revision}   correction (edit in place)
  POST   /recipes/{rid}/cookbooks {cbid}       DELETE /recipes/{rid}/cookbooks/{cb}     DELETE /recipes/{rid}

Logs carry route, status and duration only.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote

from recipeagent import card, imports
from recipeagent.domain import (
    cookbooks,
    cooked,
    grocery,
    nutrition,
    people,
    preferences,
    ratings,
    recipes,
    render,
    search,
    shares,
    shopping,
    tags,
    variations,
)
from recipeagent.domain.errors import DomainError, Forbidden, Invalid

log = logging.getLogger()
log.setLevel(logging.INFO)


@dataclass
class File:
    """A download: bytes with a type and a name, sent base64 (API Gateway decodes it)."""
    body: bytes
    content_type: str
    name: str


def _resp(status: int, body: dict | File) -> dict:
    if isinstance(body, File):
        ascii_name = body.name.encode("ascii", "ignore").decode() or "recipe"
        return {"statusCode": status, "isBase64Encoded": True, "body": base64.b64encode(body.body).decode(),
                "headers": {"content-type": body.content_type, "cache-control": "no-store",
                            "content-disposition": f'attachment; filename="{ascii_name}"; '
                                                   f"filename*=UTF-8''{quote(body.name)}"}}
    return {"statusCode": status, "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body)}


def caller(event: dict) -> dict:
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt", {}).get("claims") or {}
    if str(claims.get("email_verified", "")).lower() != "true" or not claims.get("email") or not claims.get("sub"):
        raise Forbidden("Sign in with a verified Google account.")
    return people.sign_in(claims["sub"], claims["email"], claims.get("name"))


def _body(event: dict) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    if len(raw) > 64_000:
        raise Invalid("Request too large.")
    try:
        b = json.loads(raw)
    except json.JSONDecodeError:
        raise Invalid("Body must be JSON.") from None
    if not isinstance(b, dict):
        raise Invalid("Body must be a JSON object.")
    return b


def _bool(v) -> bool | None:
    return None if v is None else bool(v)


# ── handlers: (person, event, path params) → body ──────────────────────────

def me(p, _e, _m):
    hh = [people.public(x) | {"pending_email": x.get("pending_email"), "you": x["pid"] == p["pid"]}
          for x in people.household_members(p["household"])]
    from recipeagent import usage

    return {"person": people.public(p) | {"email": p["email"]}, "household": hh,
            "household_invites": people.household_invites(p), "usage": usage.today(p["pid"]),
            "inbox_unseen": variations.unseen(p), "health": {"linked": nutrition.linked(p)}}


def me_health(p, e, _m):
    nutrition.linked(p, refresh=True)
    return me(p, e, _m)


def me_update(p, e, _m):
    people.rename(p, p["pid"], _body(e).get("name"))
    return me(people.require(p["pid"]), e, _m)


def cb_list(p, _e, _m):
    return {"cookbooks": cookbooks.list_for(p["pid"])}


def cb_create(p, e, _m):
    cb = cookbooks.create(p, _body(e).get("name"))
    return {"cbid": cb["cbid"]}


def cb_get(p, _e, m):
    return cookbooks.members(p, m[0])


def cb_update(p, e, m):
    cookbooks.rename(p, m[0], _body(e).get("name"))
    return cookbooks.members(p, m[0])


def cb_delete(p, _e, m):
    cookbooks.delete(p, m[0])
    return {"ok": True}


def cb_share(p, e, m):
    b = _body(e)
    return cookbooks.share(p, m[0], b.get("email"), b.get("role") or "viewer", bool(b.get("show_family_ratings")))


def cb_member_update(p, e, m):
    b = _body(e)
    cookbooks.update_member(p, m[0], m[1], role=b.get("role"), show_family_ratings=_bool(b.get("show_family_ratings")))
    return cookbooks.members(p, m[0])


def cb_member_remove(p, _e, m):
    cookbooks.remove_member(p, m[0], m[1])
    return {"ok": True}


def cb_invite_cancel(p, _e, m):
    cookbooks.cancel_invite(p, m[0], unquote(m[1]))
    return {"ok": True}


def hh_add(p, e, _m):
    return people.public(people.add_family(p, _body(e).get("name")))


def hh_rename(p, e, m):
    return people.public(people.rename(p, m[0], _body(e).get("name")))


def hh_remove(p, _e, m):
    people.remove_family(p, m[0])
    return {"ok": True}


def hh_invite_login(p, e, m):
    x = people.invite_login(p, m[0], _body(e).get("email"))
    return people.public(x) | {"pending_email": x["pending_email"]}


def hh_cancel_login(p, _e, m):
    return people.public(people.cancel_login_invite(p, m[0]))


def hh_accept(p, e, m):
    people.accept_household_invite(p, m[0])
    return {"ok": True}


def hh_decline(p, _e, m):
    people.decline_household_invite(p, m[0])
    return {"ok": True}


def _q(e: dict) -> dict:
    return e.get("queryStringParameters") or {}


def cb_recipes(p, e, m):
    return {"recipes": recipes.list_in(p, m[0], _q(e))}


def search_all(p, e, _m):
    return {"recipes": search.search(p, _q(e))}


def tag_list(p, _e, m):
    return {"tags": tags.list_tags(p, m[0])}


def tag_create(p, e, m):
    return tags.create(p, m[0], _body(e).get("name"))


def tag_rename(p, e, m):
    return tags.rename(p, m[0], m[1], _body(e).get("name"))


def tag_delete(p, _e, m):
    tags.delete(p, m[0], m[1])
    return {"ok": True}


def entry_tags(p, e, m):
    return {"tags": tags.set_tags(p, m[0], m[1], _body(e).get("tags"))}


def entry_cook_next(p, e, m):
    return {"cook_next": tags.set_cook_next(p, m[0], m[1], bool(_body(e).get("on")))}


def cook_next_get(p, _e, m):
    return {"recipes": search.cook_next(p, m[0])}


def cook_next_order(p, e, m):
    tags.reorder(p, m[0], _body(e).get("order"))
    return cook_next_get(p, e, m)


def recipe_rate(p, e, m):
    b = _body(e)
    n = b.get("version")
    if n is not None and not isinstance(n, int):
        raise Invalid("version must be a number.")
    ratings.rate(p, m[0], m[1], b.get("value"), n)
    r = recipes.get(p, m[0])
    return {"ratings": r["ratings"]}


def import_start(p, e, _m):
    b = _body(e)
    uploads = b.get("uploads")
    if uploads is not None and not isinstance(uploads, list):
        raise Invalid("uploads must be a list.")
    out = imports.start(p, b.get("cbid"), url=b.get("url"), text=b.get("text"), uploads=uploads,
                        force=bool(b.get("force")))
    if out["status"] == "queued":
        imports.dispatch(out["job"]["id"])
    return out


def uploads_create(p, e, _m):
    from recipeagent.ingest import media

    files = _body(e).get("files")
    if not isinstance(files, list):
        raise Invalid("files must be a list.")
    return {"uploads": media.presign(p["pid"], files)}


def import_get(p, _e, m):
    return imports.get(p, m[0])


def _view(p, rid: str, e: dict, n: int | None = None) -> dict:
    q = _q(e)
    if n is None and q.get("v"):
        try:
            n = int(q["v"])
        except ValueError:
            raise Invalid("v must be a version number.") from None
    r = recipes.get(p, rid, n)
    try:
        scale = float(q.get("scale") or 1)
    except ValueError:
        scale = 1.0
    keys = ("rid", "meta", "version", "role", "is_owner", "cookbooks", "other_cookbooks", "ratings", "raters", "similar", "house")
    if r["is_owner"]:
        variations.mark_seen(p, rid)
    return {k: r[k] for k in keys} | {
        "view": render.view(r["doc"], scale=scale, system=q.get("units") or "both"),
        "versions": variations.versions(p, rid), "feedback": variations.feedback_for(p, rid),
        "cooked": cooked.summary(p, rid),
        "proposals": variations.proposals(p, rid),
        "nutrition": nutrition.for_view(p, rid, r["version"]["n"], r["doc"])}


def _version_arg(b: dict) -> int | None:
    v = b.get("version")
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise Invalid("version must be a number.") from None


def _request_id(b: dict) -> str | None:
    rq = b.get("request_id")
    return rq if isinstance(rq, str) and re.fullmatch(r"[A-Za-z0-9_-]{8,64}", rq) else None


def nutrition_start(p, e, m):
    b = _body(e)
    r = recipes.get(p, m[0], _version_arg(b))
    if not nutrition.linked(p):
        raise Forbidden("Link healthagent first: in Slack, /health integrations enable recipes.")
    return {"nutrition": nutrition.start(p, m[0], r["version"]["n"], r["doc"], force=True)}


def log_meal(p, e, m):
    b = _body(e)
    return nutrition.log_meal(p, m[0], _version_arg(b), b.get("servings"), _request_id(b))


def save_meal(p, e, m):
    b = _body(e)
    return nutrition.save_meal(p, m[0], _version_arg(b), _request_id(b))


def recipe_get(p, e, m):
    return _view(p, m[0], e)


def recipe_correct(p, e, m):
    b = _body(e)
    try:
        rev = int(b.get("revision"))
    except (TypeError, ValueError):
        raise Invalid("revision is required.") from None
    recipes.correct(p, m[0], {"field": b.get("field"), "id": b.get("id"), "value": b.get("value")}, rev)
    return _view(p, m[0], e)


def recipe_add_cb(p, e, m):
    recipes.add_to_cookbook(p, m[0], _body(e).get("cbid"))
    return _view(p, m[0], e)


def recipe_remove_cb(p, _e, m):
    return {"deleted": recipes.remove_from_cookbook(p, m[0], m[1])}


def recipe_delete(p, _e, m):
    recipes.delete(p, m[0])
    return {"ok": True}


def recipe_pin(p, e, m):
    variations.pin(p, m[0], _body(e).get("n"))
    return _view(p, m[0], e)


def feedback_create(p, e, m):
    b = _body(e)
    n = b.get("version")
    if n is not None and not isinstance(n, int):
        raise Invalid("version must be a number.")
    out = variations.leave_feedback(p, m[0], b.get("text"), n=n, draft=b.get("draft", True) is not False)
    return {"fbid": out["feedback"]["fbid"], "proposal": out.get("proposal"), "draft_error": out.get("draft_error"),
            "feedback": variations.feedback_for(p, m[0])}


def feedback_preference(p, e, m):
    saved = variations.answer_preference(p, m[0], m[1], _body(e).get("scope"))
    return {"preference": saved, "feedback": variations.feedback_for(p, m[0])}


def proposal_create(p, e, m):
    b = _body(e)
    return variations.start_draft(p, m[0], fbid=b.get("fbid"), prefid=b.get("prefid"))


def proposal_get(p, _e, m):
    return variations.get_proposal(p, m[0], m[1])


def proposal_accept(p, e, m):
    skip = _body(e).get("skip") or []
    if not isinstance(skip, list):
        raise Invalid("skip must be a list.")
    out = variations.accept(p, m[0], m[1], skip)
    return _view(p, m[0], e, out["n"]) | {"accepted": out}


def proposal_discard(p, e, m):
    variations.discard(p, m[0], m[1])
    return _view(p, m[0], e)


def house_dismiss(p, e, m):
    preferences.dismiss(p, m[0], m[1])
    return _view(p, m[0], e)


def pref_list(p, _e, _m):
    return {"preferences": preferences.list_for(p)}


def pref_create(p, e, _m):
    b = _body(e)
    preferences.add(p, b.get("statement"), b.get("items") or [], b.get("scope"))
    return pref_list(p, e, _m)


def pref_delete(p, e, m):
    preferences.delete(p, m[0])
    return pref_list(p, e, m)


def inbox_get(p, _e, _m):
    return {"inbox": variations.inbox(p)}


def _scale(q: dict) -> float:
    try:
        return float(q.get("scale") or 1)
    except ValueError:
        return 1.0


def grocery_get(p, e, m):
    q = _q(e)
    r = recipes.get(p, m[0], int(q["v"]) if (q.get("v") or "").isdigit() else None)
    return grocery.for_view(p, m[0], r["doc"], scale=_scale(q), system=q.get("units") or "both")


def cooked_add(p, e, m):
    b = _body(e)
    return {"cooked": cooked.add(p, m[0], cooked=bool(b.get("cooked")), day=b.get("day"), note=b.get("note"))}


def cooked_remove(p, _e, m):
    return {"cooked": cooked.remove(p, m[0], m[1])}


def shop_status(p, _e, _m):
    return shopping.status(p)


def shop_connect(p, _e, _m):
    return {"url": shopping.connect_url(p)}


def shop_finish(p, e, _m):
    b = _body(e)
    return shopping.finish(p, b.get("code"), b.get("state"))


def shop_unlink(p, _e, _m):
    return shopping.unlink(p)


def shop_stores(p, e, _m):
    return {"stores": shopping.stores(p, _q(e).get("zip"))}


def shop_store(p, e, _m):
    return shopping.set_store(p, _body(e).get("id"))


def shop_match(p, e, m):
    q = _q(e)
    r = recipes.get(p, m[0], int(q["v"]) if (q.get("v") or "").isdigit() else None)
    return shopping.match(p, m[0], r["doc"], scale=_scale(q), system=q.get("units") or "both")


def shop_cart(p, e, _m):
    return shopping.add(p, _body(e).get("items"))


def grocery_check(p, e, m):
    b = _body(e)
    grocery.check(p, m[0], b.get("key"), bool(b.get("on")))
    return grocery_get(p, e, m)


def grocery_reset(p, e, m):
    grocery.new_trip(p, m[0])
    return grocery_get(p, e, m)


def share_list(p, _e, m):
    return {"shares": shares.list_for(p, m[0])}


def share_create(p, e, m):
    n = _body(e).get("version")
    if n is not None and not isinstance(n, int):
        raise Invalid("version must be a number.")
    s = shares.create(p, m[0], n)
    return {"share": s, "shares": shares.list_for(p, m[0])}


def share_revoke(p, _e, m):
    shares.revoke(p, m[0], m[1])
    return {"shares": shares.list_for(p, m[0])}


def public_share(e, m):
    q = _q(e)
    return shares.view(m[0], scale=_scale(q), system=q.get("units") or "both")


def _card_file(e: dict, parts: dict) -> File:
    q = _q(e)
    fmt = q.get("format") or "png"
    if fmt not in card.FORMATS:
        raise Invalid("format must be png or pdf.")
    from recipeagent.settings import get_settings

    view = render.view(parts["doc"], scale=_scale(q), system=q.get("units") or "both")
    data = card.render(view, parts["source"], fmt, photo=parts["photo"], layout=q.get("layout"),
                       site_url=get_settings().site_url)
    return File(data, card.FORMATS[fmt], card.filename(parts["title"], fmt))


def recipe_card(p, e, m):
    v = _q(e).get("v")
    if v and not v.isdigit():
        raise Invalid("v must be a version number.")
    return _card_file(e, shares.card_for(p, m[0], int(v) if v else None))


def public_card(e, m):
    return _card_file(e, shares.public_card(m[0]))


_ID = r"([a-z]{1,3}_[0-9a-f]{16})"
_SLUG = r"([a-z0-9][a-z0-9-]{0,39})"
_SHARE = r"([A-Za-z0-9_-]{10,64})"
PUBLIC = [("GET", rf"/api/public/shares/{_SHARE}", public_share),
          ("GET", rf"/api/public/shares/{_SHARE}/card", public_card)]
def feedback(p, e, _m):
    """The footer's "Report a problem or idea" → App Hub feedback (this account's store)."""
    from recipeagent import feedback_log

    try:
        return feedback_log.from_web(p, e)
    except ValueError as x:
        raise Invalid(str(x)) from None


ROUTES = [
    ("GET", r"/api/me", me),
    ("POST", r"/api/feedback", feedback),
    ("PATCH", r"/api/me", me_update),
    ("POST", r"/api/me/health", me_health),
    ("GET", r"/api/shop", shop_status),
    ("POST", r"/api/shop/connect", shop_connect),
    ("POST", r"/api/shop/finish", shop_finish),
    ("DELETE", r"/api/shop", shop_unlink),
    ("GET", r"/api/shop/stores", shop_stores),
    ("PUT", r"/api/shop/store", shop_store),
    ("POST", r"/api/shop/cart", shop_cart),
    ("POST", rf"/api/recipes/{_ID}/shop", shop_match),
    ("GET", r"/api/cookbooks", cb_list),
    ("POST", r"/api/cookbooks", cb_create),
    ("GET", rf"/api/cookbooks/{_ID}", cb_get),
    ("PATCH", rf"/api/cookbooks/{_ID}", cb_update),
    ("DELETE", rf"/api/cookbooks/{_ID}", cb_delete),
    ("POST", rf"/api/cookbooks/{_ID}/members", cb_share),
    ("PATCH", rf"/api/cookbooks/{_ID}/members/{_ID}", cb_member_update),
    ("DELETE", rf"/api/cookbooks/{_ID}/members/{_ID}", cb_member_remove),
    ("DELETE", rf"/api/cookbooks/{_ID}/invites/([^/]+)", cb_invite_cancel),
    ("POST", r"/api/household/members", hh_add),
    ("PATCH", rf"/api/household/members/{_ID}", hh_rename),
    ("DELETE", rf"/api/household/members/{_ID}", hh_remove),
    ("POST", rf"/api/household/members/{_ID}/login", hh_invite_login),
    ("DELETE", rf"/api/household/members/{_ID}/login", hh_cancel_login),
    ("POST", rf"/api/household/invites/{_ID}/accept", hh_accept),
    ("POST", rf"/api/household/invites/{_ID}/decline", hh_decline),
    ("GET", rf"/api/cookbooks/{_ID}/recipes", cb_recipes),
    ("GET", r"/api/search", search_all),
    ("GET", rf"/api/cookbooks/{_ID}/tags", tag_list),
    ("POST", rf"/api/cookbooks/{_ID}/tags", tag_create),
    ("PATCH", rf"/api/cookbooks/{_ID}/tags/{_SLUG}", tag_rename),
    ("DELETE", rf"/api/cookbooks/{_ID}/tags/{_SLUG}", tag_delete),
    ("PUT", rf"/api/cookbooks/{_ID}/recipes/{_ID}/tags", entry_tags),
    ("PUT", rf"/api/cookbooks/{_ID}/recipes/{_ID}/cook-next", entry_cook_next),
    ("GET", rf"/api/cookbooks/{_ID}/cook-next", cook_next_get),
    ("PUT", rf"/api/cookbooks/{_ID}/cook-next", cook_next_order),
    ("PUT", rf"/api/recipes/{_ID}/ratings/{_ID}", recipe_rate),
    ("POST", r"/api/uploads", uploads_create),
    ("POST", r"/api/imports", import_start),
    ("GET", rf"/api/imports/{_ID}", import_get),
    ("POST", rf"/api/recipes/{_ID}/nutrition", nutrition_start),
    ("POST", rf"/api/recipes/{_ID}/log-meal", log_meal),
    ("POST", rf"/api/recipes/{_ID}/save-meal", save_meal),
    ("GET", rf"/api/recipes/{_ID}", recipe_get),
    ("PATCH", rf"/api/recipes/{_ID}", recipe_correct),
    ("DELETE", rf"/api/recipes/{_ID}", recipe_delete),
    ("POST", rf"/api/recipes/{_ID}/cookbooks", recipe_add_cb),
    ("PUT", rf"/api/recipes/{_ID}/main", recipe_pin),
    ("POST", rf"/api/recipes/{_ID}/feedback", feedback_create),
    ("POST", rf"/api/recipes/{_ID}/feedback/{_ID}/preference", feedback_preference),
    ("POST", rf"/api/recipes/{_ID}/proposals", proposal_create),
    ("GET", rf"/api/recipes/{_ID}/proposals/{_ID}", proposal_get),
    ("POST", rf"/api/recipes/{_ID}/proposals/{_ID}/accept", proposal_accept),
    ("POST", rf"/api/recipes/{_ID}/proposals/{_ID}/discard", proposal_discard),
    ("POST", rf"/api/recipes/{_ID}/house/{_ID}/dismiss", house_dismiss),
    ("GET", r"/api/preferences", pref_list),
    ("POST", r"/api/preferences", pref_create),
    ("DELETE", rf"/api/preferences/{_ID}", pref_delete),
    ("GET", r"/api/inbox", inbox_get),
    ("POST", rf"/api/recipes/{_ID}/cooked", cooked_add),
    ("DELETE", rf"/api/recipes/{_ID}/cooked/{_ID}", cooked_remove),
    ("GET", rf"/api/recipes/{_ID}/grocery", grocery_get),
    ("PUT", rf"/api/recipes/{_ID}/grocery", grocery_check),
    ("DELETE", rf"/api/recipes/{_ID}/grocery", grocery_reset),
    ("GET", rf"/api/recipes/{_ID}/card", recipe_card),
    ("GET", rf"/api/recipes/{_ID}/shares", share_list),
    ("POST", rf"/api/recipes/{_ID}/shares", share_create),
    ("DELETE", rf"/api/recipes/{_ID}/shares/{_SHARE}", share_revoke),
    ("DELETE", rf"/api/recipes/{_ID}/cookbooks/{_ID}", recipe_remove_cb),
]


def route(method: str, path: str, table: list | None = None):
    for m, pattern, fn in ROUTES if table is None else table:
        if m == method and (hit := re.fullmatch(pattern, path)):
            return fn, hit.groups()
    return None, ()


def _seen(p: dict) -> None:
    from recipeagent import usage

    try:
        usage.seen(p["pid"], "web")
    except Exception:                       # the activity mark never fails a request
        log.warning(json.dumps({"event": "seen_failed"}))


# App Hub Activity: these routes count as an action by the signed-in person (name only, never content)
WEB_ACTIONS = {"import_start": "recipe_import", "recipe_rate": "recipe_rate", "log_meal": "meal_log",
               "shop_cart": "cart_send", "cb_share": "cookbook_share", "cb_create": "cookbook_create"}


def _activity(name: str, event) -> None:
    action = WEB_ACTIONS.get(name)
    if action:
        from recipeagent import apphub_usage

        claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt", {}).get("claims", {})
        apphub_usage.event(app="recipeagent", action=action, email=claims.get("email"))


def handler(event, _context):
    t0 = time.time()
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method", "GET")
    path = event.get("rawPath") or ""
    public = path.startswith("/api/public/")          # the only unauthenticated routes: nothing personal
    fn, params = route(method, path, PUBLIC if public else None)
    name = fn.__name__ if fn else "none"
    try:
        if public:
            out = _resp(200, fn(event, params)) if fn else _resp(404, {"error": "Not found."})
            out["headers"]["x-robots-tag"] = "noindex, nofollow"
        else:
            p = caller(event)
            _seen(p)
            out = _resp(200, fn(p, event, params)) if fn else _resp(404, {"error": "Not found."})
    except DomainError as e:
        out = _resp(e.status, {"error": str(e)})
    except Exception:
        log.exception("web api error")
        out = _resp(500, {"error": "Something went wrong."})
    if out["statusCode"] == 200 and not public:
        _activity(name, event)
    log.info(json.dumps({"event": "web_api", "route": name, "status": out["statusCode"],
                         "ms": int((time.time() - t0) * 1000)}))
    return out
