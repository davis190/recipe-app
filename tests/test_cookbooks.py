"""Cookbooks: roles, sharing by email, invites, show_family_ratings, leaving, deleting."""

import pytest

from recipeagent.domain import cookbooks
from recipeagent.domain.errors import Forbidden, Invalid, NotFound


def test_default_cookbook_is_private_and_permanent(sign_in):
    a = sign_in("Alex")
    default = cookbooks.list_for(a["pid"])[0]
    with pytest.raises(Invalid, match="private"):
        cookbooks.share(a, default["cbid"], "bo@example.test")
    with pytest.raises(Invalid):
        cookbooks.delete(a, default["cbid"])


def test_share_with_existing_account_adds_member_now(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Holidays")
    assert cookbooks.share(a, cb["cbid"], "BO@example.test", "editor", True)["status"] == "added"
    assert cookbooks.role_of(cb["cbid"], b["pid"]) == "editor"
    m = cookbooks.members(b, cb["cbid"])
    assert [(x["name"], x["role"]) for x in m["members"]] == [("Alex", "owner"), ("Bo", "editor")]
    assert m["members"][1]["show_family_ratings"] is True
    assert m["invites"] == []                                    # non-owners don't see invites
    assert "Holidays" in [c["name"] for c in cookbooks.list_for(b["pid"])]


def test_share_with_new_email_is_claimed_on_sign_in(sign_in):
    a = sign_in("Alex")
    cb = cookbooks.create(a, "Holidays")
    assert cookbooks.share(a, cb["cbid"], "cy@example.test")["status"] == "invited"
    assert cookbooks.members(a, cb["cbid"])["invites"] == [
        {"email": "cy@example.test", "role": "viewer", "show_family_ratings": False}]
    c = sign_in("Cy")
    assert cookbooks.role_of(cb["cbid"], c["pid"]) == "viewer"
    assert cookbooks.members(a, cb["cbid"])["invites"] == []


def test_cancelled_invite_is_not_claimed(sign_in):
    a = sign_in("Alex")
    cb = cookbooks.create(a, "Holidays")
    cookbooks.share(a, cb["cbid"], "cy@example.test")
    cookbooks.cancel_invite(a, cb["cbid"], "cy@example.test")
    c = sign_in("Cy")
    assert cookbooks.role_of(cb["cbid"], c["pid"]) is None


def test_roles_gate_actions_and_outsiders_get_not_found(sign_in):
    a, b, out = sign_in("Alex"), sign_in("Bo"), sign_in("Out")
    cb = cookbooks.create(a, "Holidays")
    cookbooks.share(a, cb["cbid"], "bo@example.test", "editor")
    with pytest.raises(NotFound):
        cookbooks.members(out, cb["cbid"])
    with pytest.raises(Forbidden):
        cookbooks.rename(b, cb["cbid"], "Mine now")
    with pytest.raises(Forbidden):
        cookbooks.share(b, cb["cbid"], "x@example.test")
    with pytest.raises(Forbidden):
        cookbooks.update_member(b, cb["cbid"], b["pid"], role="viewer")
    with pytest.raises(Invalid):
        cookbooks.share(a, cb["cbid"], "bo@example.test", "owner")


def test_show_family_ratings_by_owner_or_self_only(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    cb = cookbooks.create(a, "Holidays")
    cookbooks.share(a, cb["cbid"], "bo@example.test")
    cookbooks.share(a, cb["cbid"], "cy@example.test")
    cookbooks.update_member(b, cb["cbid"], b["pid"], show_family_ratings=True)
    with pytest.raises(Forbidden):
        cookbooks.update_member(c, cb["cbid"], b["pid"], show_family_ratings=False)
    cookbooks.update_member(a, cb["cbid"], b["pid"], show_family_ratings=False, role="editor")
    m = {x["name"]: x for x in cookbooks.members(a, cb["cbid"])["members"]}
    assert m["Bo"]["show_family_ratings"] is False and m["Bo"]["role"] == "editor"
    assert cookbooks.list_for(b["pid"])[1]["role"] == "editor"          # reverse index follows


def test_leave_remove_and_delete(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    cb = cookbooks.create(a, "Holidays")
    cookbooks.share(a, cb["cbid"], "bo@example.test")
    cookbooks.share(a, cb["cbid"], "cy@example.test")
    with pytest.raises(Forbidden):
        cookbooks.remove_member(b, cb["cbid"], c["pid"])
    cookbooks.remove_member(b, cb["cbid"], b["pid"])                     # leave
    with pytest.raises(Invalid):
        cookbooks.remove_member(a, cb["cbid"], a["pid"])                 # owner can't leave
    cookbooks.remove_member(a, cb["cbid"], c["pid"])
    assert [x["name"] for x in cookbooks.members(a, cb["cbid"])["members"]] == ["Alex"]
    cookbooks.share(a, cb["cbid"], "pending@example.test")
    cookbooks.delete(a, cb["cbid"])
    assert cookbooks.get(cb["cbid"]) is None
    assert [x["name"] for x in cookbooks.list_for(a["pid"])] == ["My recipes"]
    p = sign_in("Pending")
    assert [x["name"] for x in cookbooks.list_for(p["pid"])] == ["My recipes"]
