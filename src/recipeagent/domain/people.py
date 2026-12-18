"""People, logins and households (SPEC §2).

A **person** can rate and have preferences; a login (Google via Cognito) is optional. Every person belongs to
exactly one **household** (v1). Family members are people in your household; you can later *attach* a login to
one by inviting an email — on that email's first sign-in the login links to the existing person (their ratings
come with them). If the email already has an account, they accept on the web and their solo account merges into
the family profile.

Items (data table):
  PERSON#<pid>  PROFILE        name, household, email?, sub?, pending_email?, status (active | merged)
  LOGIN#<sub>   PERSON         pid      (claimed with put_new: the race guard for a first sign-in)
  EMAIL#<email> PERSON         pid      (people with a login only)
  HH#<hid>      META / MEMBER#<pid>
  INVITE#<email> FAMILY#<pid>  hid, by  (attach-login invite; at most one per person)
"""

from __future__ import annotations

import time

from recipeagent import db
from recipeagent.domain import ids
from recipeagent.domain.errors import Busy, Forbidden, Invalid, NotFound

_CLAIM_STALE_S = 60


def get(pid: str) -> dict | None:
    p = db.data().get(f"PERSON#{pid}", "PROFILE")
    return p if p and p.get("status") == "active" else None


def require(pid: str) -> dict:
    p = get(pid)
    if not p:
        raise NotFound("Person not found.")
    return p


def by_email(email: str) -> dict | None:
    row = db.data().get(f"EMAIL#{ids.email(email)}", "PERSON")
    return get(row["pid"]) if row else None


def by_login(sub: str) -> dict | None:
    row = db.data().get(f"LOGIN#{sub}", "PERSON")
    return get(row["pid"]) if row else None


def household_members(hid: str) -> list[dict]:
    rows = db.data().query(f"HH#{hid}", "MEMBER#")
    return [p for r in rows if (p := get(r["pid"]))]


def same_household(a: dict, pid: str) -> dict:
    """The person `pid` if they're in `a`'s household; NotFound otherwise."""
    p = get(pid)
    if not p or p["household"] != a["household"]:
        raise NotFound("Person not found.")
    return p


# ── sign-in ──────────────────────────────────────────────────────────────────

def sign_in(sub: str, email: str, display_name: str | None = None) -> dict:
    """The person for a verified Google login, creating or linking on first sign-in. Idempotent."""
    from recipeagent.domain import cookbooks

    email = ids.email(email)
    t = db.data()
    if p := by_login(sub):
        return p
    if p := by_email(email):                      # same email, new Cognito sub (e.g. pool rebuilt)
        _write_login(p, sub, email)
        return get(p["pid"])
    claim = {"pk": f"LOGIN#{sub}", "sk": "PERSON", "pid": "_claiming", "ts": int(time.time())}
    try:
        t.put_new(claim)
    except db.Conflict:
        if p := by_login(sub):
            return p
        row = t.get(f"LOGIN#{sub}", "PERSON") or {}
        if row.get("pid") != "_claiming" or int(time.time()) - int(row.get("ts", 0)) < _CLAIM_STALE_S:
            raise Busy("Setting up your account — try again in a moment.") from None
        t.put(claim)                                # an earlier attempt died mid-setup: take over

    invite = next(iter(t.query(f"INVITE#{email}", "FAMILY#")), None)
    target = get(invite["pid"]) if invite else None
    if target and not target.get("sub"):
        t.delete(f"INVITE#{email}", invite["sk"])
        target.pop("pending_email", None)
        t.put(target)
        _write_login(target, sub, email)
        p = get(target["pid"])
        cookbooks.create_default(p["pid"])
    else:
        p = _new_person(display_name or email.split("@")[0], hid=None, sub=sub, email=email)
        _write_login(p, sub, email)
        cookbooks.create_default(p["pid"])
    cookbooks.claim_invites(email, p["pid"])
    return get(p["pid"])


def _write_login(p: dict, sub: str, email: str) -> None:
    t = db.data()
    p = {**p, "sub": sub, "email": email}
    t.put(p)
    t.put({"pk": f"LOGIN#{sub}", "sk": "PERSON", "pid": p["pid"], "at": ids.now()})
    t.put({"pk": f"EMAIL#{email}", "sk": "PERSON", "pid": p["pid"]})


def _new_person(display_name: str, *, hid: str | None, sub: str | None = None, email: str | None = None) -> dict:
    t = db.data()
    pid = ids.new_id("p")
    if hid is None:
        hid = ids.new_id("hh")
        t.put({"pk": f"HH#{hid}", "sk": "META", "hid": hid, "created_by": pid, "at": ids.now()})
    p = {"pk": f"PERSON#{pid}", "sk": "PROFILE", "pid": pid, "name": ids.name(display_name), "household": hid,
         "status": "active", "created_at": ids.now()}
    if sub:
        p |= {"sub": sub, "email": email}
    t.put(p)
    t.put({"pk": f"HH#{hid}", "sk": f"MEMBER#{pid}", "pid": pid})
    return p


# ── profile & household ──────────────────────────────────────────────────────

def rename(actor: dict, pid: str, new_name: str) -> dict:
    p = same_household(actor, pid)
    p["name"] = ids.name(new_name)
    db.data().put(p)
    return p


def add_family(actor: dict, display_name: str) -> dict:
    if len(household_members(actor["household"])) >= 20:
        raise Invalid("A household can have at most 20 people.")
    return _new_person(display_name, hid=actor["household"])


def remove_family(actor: dict, pid: str) -> None:
    p = same_household(actor, pid)
    if p.get("sub"):
        raise Forbidden("People with their own login can't be removed from a household in v1.")
    t = db.data()
    if p.get("pending_email"):
        t.delete(f"INVITE#{p['pending_email']}", f"FAMILY#{pid}")
    t.delete(f"HH#{p['household']}", f"MEMBER#{pid}")
    t.put({**p, "status": "removed", "removed_at": ids.now()})


def invite_login(actor: dict, pid: str, email: str) -> dict:
    """Attach a login to a family member: the next sign-in (or acceptance) by `email` becomes this person."""
    p = same_household(actor, pid)
    if p.get("sub"):
        raise Invalid(f"{p['name']} already has a login.")
    email = ids.email(email)
    if (existing := by_email(email)) and existing["household"] == actor["household"]:
        raise Invalid("That email already belongs to someone in your household.")
    t = db.data()
    if old := p.get("pending_email"):
        t.delete(f"INVITE#{old}", f"FAMILY#{pid}")
    t.put({"pk": f"INVITE#{email}", "sk": f"FAMILY#{pid}", "pid": pid, "hid": actor["household"],
           "by": actor["pid"], "at": ids.now()})
    p["pending_email"] = email
    t.put(p)
    return p


def cancel_login_invite(actor: dict, pid: str) -> dict:
    p = same_household(actor, pid)
    if email := p.pop("pending_email", None):
        db.data().delete(f"INVITE#{email}", f"FAMILY#{pid}")
        db.data().put(p)
    return p


def household_invites(person: dict) -> list[dict]:
    """Attach-login invites waiting for this (already signed-in) person to accept."""
    out = []
    for r in db.data().query(f"INVITE#{person['email']}", "FAMILY#"):
        target, inviter = get(r["pid"]), get(r["by"])
        if target and not target.get("sub"):
            out.append({"pid": r["pid"], "as_name": target["name"], "invited_by": inviter["name"] if inviter else None})
    return out


def accept_household_invite(person: dict, pid: str) -> dict:
    """Merge this solo account into the family profile `pid` (one household per person in v1)."""
    from recipeagent.domain import cookbooks

    t = db.data()
    invite = t.get(f"INVITE#{person['email']}", f"FAMILY#{pid}")
    target = get(pid)
    if not invite or not target or target.get("sub"):
        raise NotFound("That invite is no longer valid.")
    if len(household_members(person["household"])) > 1:
        raise Invalid("You already share a household with others. Leaving a household isn't supported in v1.")
    t.delete(f"INVITE#{person['email']}", f"FAMILY#{pid}")
    target.pop("pending_email", None)
    _write_login(target, person["sub"], person["email"])
    cookbooks.transfer(person["pid"], pid)
    from recipeagent.domain import preferences, ratings, recipes

    recipes.transfer_owner(person["pid"], pid)
    ratings.transfer(person["pid"], pid)
    from recipeagent.domain import cooked

    cooked.transfer(person["pid"], pid, target["household"])
    preferences.transfer(person, target["household"], pid)
    t.delete(f"HH#{person['household']}", f"MEMBER#{person['pid']}")
    t.put({**person, "status": "merged", "merged_into": pid, "sub": None, "email": None})
    return get(pid)


def decline_household_invite(person: dict, pid: str) -> None:
    t = db.data()
    if not t.get(f"INVITE#{person['email']}", f"FAMILY#{pid}"):
        raise NotFound("That invite is no longer valid.")
    t.delete(f"INVITE#{person['email']}", f"FAMILY#{pid}")
    if (target := get(pid)) and target.get("pending_email") == person["email"]:
        target.pop("pending_email")
        t.put(target)


def public(p: dict) -> dict:
    """What other people may see about a person."""
    return {"pid": p["pid"], "name": p["name"], "has_login": bool(p.get("sub"))}
