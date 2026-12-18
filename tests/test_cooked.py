"""Cooked it + kitchen notes (domain/cooked.py), the "cooked before" search filter, and who sees what."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from recipeagent.domain import cookbooks, cooked, people, ratings, recipes, search, shares
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.handlers import web_api
from tests.test_extras import add


def test_log_cooked_with_a_note_and_household_counts(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    s = cooked.summary(a, rid)
    assert s == {"count": 0, "last": None, "before": False, "entries": []}
    cooked.add(a, rid, cooked=True, day="2026-12-01", note="Doubled the garlic.  Kids loved it")
    s = cooked.add(a, rid, cooked=True)                              # today
    today = datetime.now(UTC).date().isoformat()
    assert s["count"] == 2 and s["last"] == today and s["before"] is True
    assert s["entries"][0]["day"] == today and s["entries"][1]["note"] == "Doubled the garlic. Kids loved it"
    s = cooked.add(a, rid, cooked=False, note="Next time: less salt")
    assert s["count"] == 2 and len(s["entries"]) == 3                 # a note alone isn't a cook


def test_rules(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    with pytest.raises(Invalid):
        cooked.add(a, rid, cooked=False, note="   ")
    with pytest.raises(Invalid):
        cooked.add(a, rid, cooked=True, day=(datetime.now(UTC).date() + timedelta(5)).isoformat())
    with pytest.raises(Invalid):
        cooked.add(a, rid, cooked=True, day="12/01/2026")
    with pytest.raises(Invalid):
        cooked.add(a, rid, cooked=False, note="x" * 1001)
    stranger = sign_in("Sam")
    with pytest.raises(NotFound):
        cooked.add(stranger, rid, cooked=True)


def test_who_sees_notes_and_who_can_delete(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    fam = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, fam, "bo@example.test", "editor")
    rid = add(a, fam)
    s = cooked.add(b, rid, cooked=True, note="Great on a Tuesday")
    cid = s["entries"][0]["cid"]
    assert [e["by"] for e in cooked.summary(a, rid)["entries"]] == ["Bo"]      # members see each other's notes
    assert cooked.summary(a, rid)["before"] is False                            # Bo's household, not Alex's
    with pytest.raises(Forbidden):
        cooked.remove(a, rid, cid)
    with pytest.raises(NotFound):
        cooked.add(c, rid, cooked=True)                                         # a stranger can't see the recipe
    assert cooked.remove(b, rid, cid)["entries"] == []
    pub = shares.create(a, rid, None)
    cooked.add(a, rid, cooked=True, note="secret family note")
    assert "secret family note" not in json.dumps(shares.view(pub["token"], scale=1, system="both"))


def test_cooked_before_filter_counts_logs_and_ratings(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    fam = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, fam, "bo@example.test", "editor")
    r1, r2, r3 = add(a, fam), add(a, fam), add(a, fam)
    cooked.add(a, r1, cooked=True)
    ratings.rate(a, r2, a["pid"], "good")                                       # rated → cooked before
    cooked.add(b, r3, cooked=True)                                              # Bo's household only
    yes = {h["rid"] for h in search.search(a, {"cooked": "yes"})}
    no = {h["rid"] for h in search.search(a, {"cooked": "no"})}
    assert yes == {r1, r2} and r3 in no and r1 not in no
    assert {h["rid"] for h in search.search(b, {"cooked": "yes"})} == {r3}
    hit = next(h for h in search.search(a, {}) if h["rid"] == r1)
    assert hit["cooked"] is True


def test_new_cookbook_entry_and_removal_keep_the_cooked_map(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    cid = cooked.add(a, rid, cooked=True)["entries"][0]["cid"]
    other = cookbooks.create(a, "Weeknights")["cbid"]
    recipes.add_to_cookbook(a, rid, other)
    assert {h["rid"] for h in search.search(a, {"cooked": "yes"}, only_cbid=other)} == {rid}
    cooked.remove(a, rid, cid)
    assert search.search(a, {"cooked": "yes"}, only_cbid=other) == []


def test_merge_moves_entries_to_the_family_profile(sign_in):
    a = sign_in("Alex")
    mia = people.add_family(a, "Mia")
    m = sign_in("Mia", "mia@example.test")                    # signed up on her own first
    fam = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, fam, "mia@example.test", "viewer")
    rid = add(a, fam)
    cooked.add(m, rid, cooked=True, note="from my own account")
    assert cooked.summary(a, rid)["count"] == 0               # Mia's solo household, not Alex's
    people.invite_login(a, mia["pid"], "mia@example.test")
    people.accept_household_invite(m, mia["pid"])
    s = cooked.summary(a, rid)
    assert s["count"] == 1 and s["entries"][0]["by"] == "Mia"  # now the family's


def test_routes(sign_in):
    a = sign_in("Alex")
    rid = add(a)

    def call(method, path, body=None):
        claims = {"sub": a["sub"], "email": a["email"], "email_verified": "true"}
        r = web_api.handler({"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": claims}}},
                             "rawPath": path, "body": json.dumps(body or {}), "queryStringParameters": None}, None)
        return r["statusCode"], json.loads(r["body"])

    s, b = call("POST", f"/api/recipes/{rid}/cooked", {"cooked": True, "note": "yum"})
    assert s == 200 and b["cooked"]["count"] == 1
    cid = b["cooked"]["entries"][0]["cid"]
    assert call("GET", f"/api/recipes/{rid}")[1]["cooked"]["entries"][0]["note"] == "yum"
    assert call("DELETE", f"/api/recipes/{rid}/cooked/{cid}")[1]["cooked"]["count"] == 0
    assert call("POST", f"/api/recipes/{rid}/cooked", {})[0] == 400
