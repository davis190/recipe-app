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

Logs carry route, status and duration only.
"""

from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import unquote

from recipeagent.domain import cookbooks, people
from recipeagent.domain.errors import DomainError, Forbidden, Invalid

log = logging.getLogger()
log.setLevel(logging.INFO)


def _resp(status: int, body: dict) -> dict:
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
        import base64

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
    return {"person": people.public(p) | {"email": p["email"]}, "household": hh,
            "household_invites": people.household_invites(p)}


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


_ID = r"([a-z]{1,3}_[0-9a-f]{16})"
ROUTES = [
    ("GET", r"/api/me", me),
    ("PATCH", r"/api/me", me_update),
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
]


def route(method: str, path: str):
    for m, pattern, fn in ROUTES:
        if m == method and (hit := re.fullmatch(pattern, path)):
            return fn, hit.groups()
    return None, ()


def handler(event, _context):
    t0 = time.time()
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method", "GET")
    path = event.get("rawPath") or ""
    fn, params = route(method, path)
    name = fn.__name__ if fn else "none"
    try:
        p = caller(event)
        if not fn:
            out = _resp(404, {"error": "Not found."})
        else:
            out = _resp(200, fn(p, event, params))
    except DomainError as e:
        out = _resp(e.status, {"error": str(e)})
    except Exception:
        log.exception("web api error")
        out = _resp(500, {"error": "Something went wrong."})
    log.info(json.dumps({"event": "web_api", "route": name, "status": out["statusCode"],
                         "ms": int((time.time() - t0) * 1000)}))
    return out
