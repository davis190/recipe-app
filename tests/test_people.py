"""People, logins, households, attaching a login to a family member."""

import pytest

from recipeagent import db
from recipeagent.domain import cookbooks, people
from recipeagent.domain.errors import Busy, Forbidden, Invalid, NotFound


def test_first_sign_in_creates_person_household_and_private_default_cookbook(sign_in):
    a = sign_in("Alex")
    assert a["email"] == "alex@example.test" and a["name"] == "Alex"
    assert [m["pid"] for m in people.household_members(a["household"])] == [a["pid"]]
    cbs = cookbooks.list_for(a["pid"])
    assert [(c["name"], c["default"], c["role"]) for c in cbs] == [("My recipes", True, "owner")]


def test_sign_in_is_idempotent_and_email_is_case_insensitive(sign_in):
    a = sign_in("Alex", "Alex@Example.TEST", sub="s1")
    assert sign_in("Alex", "alex@example.test", sub="s1")["pid"] == a["pid"]
    # same email, new Cognito sub (pool rebuilt) → same person
    assert sign_in("Alex", "alex@example.test", sub="s2")["pid"] == a["pid"]
    assert len(cookbooks.list_for(a["pid"])) == 1


def test_concurrent_first_sign_in_is_busy_then_stale_claim_is_taken_over(sign_in, monkeypatch):
    db.data().put_new({"pk": "LOGIN#s9", "sk": "PERSON", "pid": "_claiming", "ts": 10**10})
    with pytest.raises(Busy):
        people.sign_in("s9", "late@example.test")
    db.data().put({"pk": "LOGIN#s9", "sk": "PERSON", "pid": "_claiming", "ts": 0})
    assert people.sign_in("s9", "late@example.test")["email"] == "late@example.test"


def test_family_members_without_login(sign_in):
    a = sign_in("Alex")
    kid = people.add_family(a, "Mia")
    assert not kid.get("sub")
    assert {m["name"] for m in people.household_members(a["household"])} == {"Alex", "Mia"}
    people.rename(a, kid["pid"], "  Mia   Rose ")
    assert people.get(kid["pid"])["name"] == "Mia Rose"
    # family members without a login get no cookbook
    assert cookbooks.list_for(kid["pid"]) == []
    # someone outside the household can't touch them
    b = sign_in("Bo")
    with pytest.raises(NotFound):
        people.rename(b, kid["pid"], "x")
    people.remove_family(a, kid["pid"])
    assert people.get(kid["pid"]) is None


def test_attach_login_links_on_first_sign_in(sign_in):
    a = sign_in("Alex")
    sam = people.add_family(a, "Sam")
    people.invite_login(a, sam["pid"], "Sam@Example.test")
    s = sign_in("Samantha", "sam@example.test")
    assert s["pid"] == sam["pid"] and s["household"] == a["household"] and s["name"] == "Sam"
    assert "pending_email" not in s
    assert [c["name"] for c in cookbooks.list_for(s["pid"])] == ["My recipes"]
    with pytest.raises(Forbidden):
        people.remove_family(a, s["pid"])
    with pytest.raises(Invalid):
        people.invite_login(a, s["pid"], "other@example.test")


def test_attach_login_replaces_and_cancels_pending_invite(sign_in):
    a = sign_in("Alex")
    sam = people.add_family(a, "Sam")
    people.invite_login(a, sam["pid"], "one@example.test")
    people.invite_login(a, sam["pid"], "two@example.test")
    assert sign_in("One", "one@example.test")["pid"] != sam["pid"]       # old invite is gone
    people.cancel_login_invite(a, sam["pid"])
    assert sign_in("Two", "two@example.test")["pid"] != sam["pid"]


def test_existing_account_accepts_and_merges_into_family_profile(sign_in):
    a = sign_in("Alex")
    sam = people.add_family(a, "Sam")
    s = sign_in("Sam", "sam@example.test")                   # signed up on their own first
    own = cookbooks.create(s, "Sam's baking")
    people.invite_login(a, sam["pid"], "sam@example.test")
    assert people.household_invites(s) == [{"pid": sam["pid"], "as_name": "Sam", "invited_by": "Alex"}]
    merged = people.accept_household_invite(s, sam["pid"])
    assert merged["pid"] == sam["pid"] and merged["household"] == a["household"]
    assert people.get(s["pid"]) is None
    assert people.by_email("sam@example.test")["pid"] == sam["pid"]
    assert people.by_login("sub-sam@example.test")["pid"] == sam["pid"]
    names = {c["name"]: c["role"] for c in cookbooks.list_for(sam["pid"])}
    assert names == {"My recipes": "owner", "Sam's baking": "owner"}
    assert cookbooks.get(own["cbid"])["owner"] == sam["pid"]


def test_cannot_merge_when_already_sharing_a_household(sign_in):
    a = sign_in("Alex")
    sam = people.add_family(a, "Sam")
    s = sign_in("Sam", "sam@example.test")
    people.add_family(s, "Sam's kid")
    people.invite_login(a, sam["pid"], "sam@example.test")
    with pytest.raises(Invalid, match="v1"):
        people.accept_household_invite(s, sam["pid"])
    people.decline_household_invite(s, sam["pid"])
    assert people.household_invites(s) == []
    assert "pending_email" not in people.get(sam["pid"])
