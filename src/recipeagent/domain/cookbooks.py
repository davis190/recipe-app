"""Cookbooks: shared lists of recipes with members (SPEC §2).

Every signed-in person has a private default cookbook ("My recipes") that can't be shared or deleted. Other
cookbooks are shared by the owner by email, with a role (viewer | editor) and `show_family_ratings` (default off:
whether that member's family members' ratings are visible to the cookbook). An email without an account gets a
pending invite that is claimed on first sign-in.

Items (data table):
  CB#<cbid>      META            name, owner, default, created_at
  CB#<cbid>      MEMBER#<pid>    role, show_family_ratings, added_by, at
  PERSON#<pid>   CB#<cbid>       role                       (reverse index: a person's cookbooks)
  CB#<cbid>      INVITE#<email>  role, show_family_ratings, by
  INVITE#<email> CB#<cbid>       (same — claimed at sign-in)
"""

from __future__ import annotations

from recipeagent import db
from recipeagent.domain import access, ids, people
from recipeagent.domain.errors import Forbidden, Invalid, NotFound

DEFAULT_NAME = "My recipes"
MAX_MEMBERS = 50


def get(cbid: str) -> dict | None:
    return db.data().get(f"CB#{cbid}", "META")


def role_of(cbid: str, pid: str) -> str | None:
    m = db.data().get(f"CB#{cbid}", f"MEMBER#{pid}")
    return m["role"] if m else None


def require(actor: dict, cbid: str, needed: str = "viewer") -> tuple[dict, str]:
    role = role_of(cbid, actor["pid"])
    access.require(role, needed)
    cb = get(cbid)
    if not cb:
        raise NotFound("Cookbook not found.")
    return cb, role


def _add_member(cbid: str, pid: str, role: str, show_family_ratings: bool, by: str) -> None:
    t = db.data()
    t.put({"pk": f"CB#{cbid}", "sk": f"MEMBER#{pid}", "pid": pid, "role": role,
           "show_family_ratings": bool(show_family_ratings), "added_by": by, "at": ids.now()})
    t.put({"pk": f"PERSON#{pid}", "sk": f"CB#{cbid}", "cbid": cbid, "role": role})


def _drop_member(cbid: str, pid: str) -> None:
    t = db.data()
    t.delete(f"CB#{cbid}", f"MEMBER#{pid}")
    t.delete(f"PERSON#{pid}", f"CB#{cbid}")


def _create(owner_pid: str, name: str, *, default: bool) -> dict:
    cbid = ids.new_id("cb")
    cb = {"pk": f"CB#{cbid}", "sk": "META", "cbid": cbid, "name": ids.name(name, what="Cookbook name"),
          "owner": owner_pid, "default": default, "created_at": ids.now()}
    db.data().put_new(cb)
    _add_member(cbid, owner_pid, "owner", False, owner_pid)
    return cb


def create_default(pid: str) -> dict:
    for cb in list_for(pid):
        if cb["default"] and cb["role"] == "owner":
            return cb
    return _create(pid, DEFAULT_NAME, default=True)


def create(actor: dict, name: str) -> dict:
    if sum(1 for c in list_for(actor["pid"]) if c["role"] == "owner") >= 50:
        raise Invalid("You can own at most 50 cookbooks.")
    return _create(actor["pid"], name, default=False)


def list_for(pid: str) -> list[dict]:
    out = []
    for r in db.data().query(f"PERSON#{pid}", "CB#"):
        if cb := get(r["cbid"]):
            out.append({"cbid": cb["cbid"], "name": cb["name"], "default": cb["default"], "role": r["role"],
                        "owner": cb["owner"]})
    out.sort(key=lambda c: (not c["default"], c["name"].lower()))
    return out


def rename(actor: dict, cbid: str, name: str) -> dict:
    cb, _ = require(actor, cbid, "owner")
    cb["name"] = ids.name(name, what="Cookbook name")
    db.data().put(cb)
    return cb


def delete(actor: dict, cbid: str) -> None:
    cb, _ = require(actor, cbid, "owner")
    if cb["default"]:
        raise Invalid("Your default cookbook can't be deleted.")
    t = db.data()
    for m in t.query(f"CB#{cbid}", "MEMBER#"):
        _drop_member(cbid, m["pid"])
    for inv in t.query(f"CB#{cbid}", "INVITE#"):
        t.delete(f"CB#{cbid}", inv["sk"])
        t.delete(f"INVITE#{inv['email']}", f"CB#{cbid}")
    t.delete(f"CB#{cbid}", "META")
    # Recipes (phase 2): remove this cookbook's entries; a recipe in no cookbook is deleted.


def members(actor: dict, cbid: str) -> dict:
    cb, role = require(actor, cbid, "viewer")
    t = db.data()
    out = []
    for m in t.query(f"CB#{cbid}", "MEMBER#"):
        if p := people.get(m["pid"]):
            out.append({**people.public(p), "role": m["role"], "show_family_ratings": m["show_family_ratings"]})
    out.sort(key=lambda m: (-access.RANK[m["role"]], m["name"].lower()))
    invites = []
    if role == "owner":
        invites = [{"email": i["email"], "role": i["role"], "show_family_ratings": i["show_family_ratings"]}
                   for i in t.query(f"CB#{cbid}", "INVITE#")]
    return {"cookbook": {"cbid": cbid, "name": cb["name"], "default": cb["default"], "role": role},
            "members": out, "invites": invites}


def share(actor: dict, cbid: str, email: str, role: str = "viewer", show_family_ratings: bool = False) -> dict:
    """Owner adds someone by email. Existing accounts join right away; others get a pending invite."""
    cb, _ = require(actor, cbid, "owner")
    if cb["default"]:
        raise Invalid(f"“{DEFAULT_NAME}” is private. Create a cookbook to share.")
    if role not in access.SHAREABLE_ROLES:
        raise Invalid("Role must be viewer or editor.")
    email = ids.email(email)
    t = db.data()
    if len(t.query(f"CB#{cbid}", "MEMBER#")) + len(t.query(f"CB#{cbid}", "INVITE#")) >= MAX_MEMBERS:
        raise Invalid(f"A cookbook can have at most {MAX_MEMBERS} members.")
    if p := people.by_email(email):
        if p["pid"] == actor["pid"]:
            raise Invalid("You already own this cookbook.")
        if role_of(cbid, p["pid"]) == "owner":
            raise Invalid("That person owns this cookbook.")
        _add_member(cbid, p["pid"], role, show_family_ratings, actor["pid"])
        return {"status": "added", "member": people.public(p)}
    inv = {"email": email, "role": role, "show_family_ratings": bool(show_family_ratings), "by": actor["pid"],
           "cbid": cbid, "at": ids.now()}
    t.put({"pk": f"CB#{cbid}", "sk": f"INVITE#{email}", **inv})
    t.put({"pk": f"INVITE#{email}", "sk": f"CB#{cbid}", **inv})
    return {"status": "invited", "email": email}


def cancel_invite(actor: dict, cbid: str, email: str) -> None:
    require(actor, cbid, "owner")
    email = ids.email(email)
    db.data().delete(f"CB#{cbid}", f"INVITE#{email}")
    db.data().delete(f"INVITE#{email}", f"CB#{cbid}")


def update_member(actor: dict, cbid: str, pid: str, *, role: str | None = None,
                  show_family_ratings: bool | None = None) -> dict:
    """Owner changes roles. The owner or the member themself can change that member's show_family_ratings."""
    _, my_role = require(actor, cbid, "viewer")
    m = db.data().get(f"CB#{cbid}", f"MEMBER#{pid}")
    if not m:
        raise NotFound("Member not found.")
    if role is not None:
        if my_role != "owner":
            raise Forbidden("Only the owner can change roles.")
        if m["role"] == "owner" or role not in access.SHAREABLE_ROLES:
            raise Invalid("Role must be viewer or editor, and the owner's role can't change.")
        m["role"] = role
    if show_family_ratings is not None:
        if my_role != "owner" and pid != actor["pid"]:
            raise Forbidden("Only the owner or that member can change this.")
        m["show_family_ratings"] = bool(show_family_ratings)
    _add_member(cbid, pid, m["role"], m["show_family_ratings"], m.get("added_by", actor["pid"]))
    return m


def remove_member(actor: dict, cbid: str, pid: str) -> None:
    """Owner removes a member, or a member leaves. The owner can't leave."""
    _, my_role = require(actor, cbid, "viewer")
    target = role_of(cbid, pid)
    if target is None:
        raise NotFound("Member not found.")
    if target == "owner":
        raise Invalid("The owner can't leave their cookbook. Delete it instead.")
    if my_role != "owner" and pid != actor["pid"]:
        raise Forbidden("Only the owner can remove other members.")
    _drop_member(cbid, pid)


def claim_invites(email: str, pid: str) -> int:
    """On sign-in: turn pending cookbook invites for `email` into memberships."""
    t = db.data()
    n = 0
    for inv in t.query(f"INVITE#{email}", "CB#"):
        if get(inv["cbid"]) and role_of(inv["cbid"], pid) is None:
            _add_member(inv["cbid"], pid, inv["role"], inv["show_family_ratings"], inv["by"])
            n += 1
        t.delete(f"INVITE#{email}", inv["sk"])
        t.delete(f"CB#{inv['cbid']}", f"INVITE#{email}")
    return n


def transfer(old_pid: str, new_pid: str) -> None:
    """Account merge: move every membership (and cookbook ownership) from old to new, keeping the higher role."""
    t = db.data()
    for r in t.query(f"PERSON#{old_pid}", "CB#"):
        cbid = r["cbid"]
        m = t.get(f"CB#{cbid}", f"MEMBER#{old_pid}") or {}
        current = role_of(cbid, new_pid)
        role = max(r["role"], current or "viewer", key=access.RANK.__getitem__)
        _drop_member(cbid, old_pid)
        _add_member(cbid, new_pid, role, m.get("show_family_ratings", False), m.get("added_by", old_pid))
        cb = get(cbid)
        if cb and cb["owner"] == old_pid:
            cb["owner"] = new_pid
            t.put(cb)
