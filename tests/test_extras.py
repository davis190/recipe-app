"""Phase 7: grocery list, public share links (and the unauthenticated route), aisle edits."""

import json
from pathlib import Path

import pytest

from recipeagent.domain import cookbooks, grocery, ratings, recipes, schema, shares
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.handlers import web_api

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())


def base_doc():
    return schema.normalize(json.loads(json.dumps(DRAFT["recipes"][0])), SOURCE)


def add(p, cbid=None, doc=None):
    return recipes.create(p, cbid or cookbooks.list_for(p["pid"])[0]["cbid"], doc or base_doc(),
                          {"kind": "url", "url": "https://example.test/b", "site": "example.test",
                           "creator": {"name": "Chef Jo", "handle": None}})["rid"]


def _ev(p, method, path, body=None, q=None):
    claims = {"sub": p["sub"], "email": p["email"], "email_verified": "true"} if p else {}
    return {"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": claims}}},
            "rawPath": path, "body": json.dumps(body or {}), "queryStringParameters": q}


# ── grocery ─────────────────────────────────────────────────────────────────

def test_grocery_groups_by_aisle_scales_and_combines_same_item():
    doc = base_doc()
    doc["ingredients"].append({**doc["ingredients"][1], "id": "i99"})        # sugar again, 1 cup
    groups = grocery.build(doc, scale=2, system="us")
    aisles = [g["aisle"] for g in groups]
    assert aisles == [a for a in schema.AISLES if a in aisles]                 # store order
    sugar = [i for g in groups for i in g["items"] if i["item"] == "sugar"]
    assert len(sugar) == 1 and sugar[0]["amount"] == "4 cups"                  # (1 + 1) × 2
    assert grocery.build(doc)[0]["aisle"] in schema.AISLES
    txt = grocery.text("Brownies", groups, 8)
    assert txt.startswith("Brownies (serves 8)") and "- 4 cups sugar" in txt


def test_checks_are_per_person_and_new_trip_clears(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "viewer")
    rid = add(a, cb)
    key = grocery.build(recipes.get(a, rid)["doc"])[0]["items"][0]["key"]
    grocery.check(a, rid, key, True)
    assert grocery.checked(a, rid) == {key} and grocery.checked(b, rid) == set()
    view = grocery.for_view(a, rid, recipes.get(a, rid)["doc"], scale=1, system="both")
    assert view["checked"] == [key]
    first = view["groups"][0]["items"][0]
    assert f"- {first['amount']} {first['item']}" not in view["text"]           # checked items leave the copy text
    grocery.new_trip(a, rid)
    assert grocery.checked(a, rid) == set()


def test_editors_change_an_ingredients_aisle(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    rev = recipes.get(a, rid)["version"]["revision"]
    recipes.correct(a, rid, {"field": "ingredient.aisle", "id": "i2", "value": "pantry"}, rev)
    assert next(i for i in recipes.get(a, rid)["doc"]["ingredients"] if i["id"] == "i2")["aisle"] == "pantry"
    with pytest.raises(Invalid):
        recipes.correct(a, rid, {"field": "ingredient.aisle", "id": "i2", "value": "garage"}, rev + 1)


# ── share links ─────────────────────────────────────────────────────────────

def test_share_link_shows_the_recipe_and_nothing_personal(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    rid = add(a)
    ratings.rate(a, rid, a["pid"], "awesome")
    s = shares.create(a, rid)
    out = shares.view(s["token"])
    assert out["title"] == "Espresso Brownies" and out["source"]["creator"]["name"] == "Chef Jo"
    blob = json.dumps(out)
    for secret in ("Alex", "awesome", a["pid"], "owner", "cookbook"):
        assert secret not in blob
    with pytest.raises(NotFound):                       # Bo can't see the recipe, so can't revoke it either
        shares.revoke(b, rid, s["token"])
    shares.revoke(a, rid, s["token"])
    with pytest.raises(NotFound):
        shares.view(s["token"])
    s2 = shares.create(a, rid)
    recipes.delete(a, rid)
    with pytest.raises(NotFound):
        shares.view(s2["token"])


def test_viewers_cannot_make_links_and_a_link_can_pin_a_version(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "viewer")
    rid = add(a, cb)
    with pytest.raises(Forbidden):
        shares.create(b, rid)
    assert shares.list_for(b, rid) == []
    s = shares.create(a, rid, 1)
    assert s["n"] == 1 and shares.list_for(a, rid)[0]["yours"]
    with pytest.raises(NotFound):
        shares.create(a, rid, 7)


def test_public_route_needs_no_sign_in_and_says_noindex(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    r = web_api.handler(_ev(a, "POST", f"/api/recipes/{rid}/shares", {}), None)
    token = json.loads(r["body"])["share"]["token"]
    r = web_api.handler(_ev(None, "GET", f"/api/public/shares/{token}", q={"scale": "2", "units": "metric"}), None)
    assert r["statusCode"] == 200 and r["headers"]["x-robots-tag"] == "noindex, nofollow"
    assert json.loads(r["body"])["view"]["scale"] == 2
    assert web_api.handler(_ev(None, "GET", "/api/public/shares/nope-nope-nope"), None)["statusCode"] == 404
    assert web_api.handler(_ev(None, "GET", "/api/public/other"), None)["statusCode"] == 404
    assert web_api.handler(_ev(None, "GET", f"/api/recipes/{rid}"), None)["statusCode"] == 403   # still private
    g = json.loads(web_api.handler(_ev(a, "GET", f"/api/recipes/{rid}/grocery", q={"scale": "2"}), None)["body"])
    key = g["groups"][0]["items"][0]["key"]
    g = json.loads(web_api.handler(_ev(a, "PUT", f"/api/recipes/{rid}/grocery", {"key": key, "on": True}), None)["body"])
    assert g["checked"] == [key]
    g = json.loads(web_api.handler(_ev(a, "DELETE", f"/api/recipes/{rid}/grocery"), None)["body"])
    assert g["checked"] == []


def test_recipe_view_counts_holding_cookbooks_the_caller_isnt_in(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    fam = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, fam, "bo@example.test", "editor")
    rid = add(a)                                                   # in Alex's own "My recipes"
    recipes.add_to_cookbook(a, rid, fam)
    mine, bos = recipes.get(a, rid), recipes.get(b, rid)
    assert len(mine["cookbooks"]) == 2 and mine["other_cookbooks"] == 0
    assert [c["name"] for c in bos["cookbooks"]] == ["Family"] and bos["other_cookbooks"] == 1   # a count, no names
    assert recipes.remove_from_cookbook(b, rid, fam) is False      # still in Alex's cookbook: not deleted
    with pytest.raises(NotFound):
        recipes.get(b, rid)                                        # …but Bo can't see it any more
    own = next(c["cbid"] for c in cookbooks.list_for(a["pid"]) if c["cbid"] != fam)
    assert recipes.remove_from_cookbook(a, rid, own) is True     # the last cookbook holding it: deleted


def test_app_hub_event_per_model_call_carries_email_and_tokens_never_content(sign_in, monkeypatch):
    from types import SimpleNamespace

    from recipeagent import apphub_usage, llm

    sent = []
    monkeypatch.setattr(apphub_usage, "report", lambda **kw: sent.append(kw))
    me = sign_in("Pat", "pat@example.test")
    msg = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="secret recipe")],
                          usage=SimpleNamespace(input_tokens=900, output_tokens=120, cache_read_input_tokens=50,
                                                cache_creation_input_tokens=0))
    llm._report("extractor", "claude-x", msg, 1234, me["pid"])
    assert sent == [{"app": "recipeagent", "model": "claude-x", "email": "pat@example.test", "agent": "extractor",
                     "feature": "extractor", "ok": True, "latency_ms": 1234,
                     "tokens": {"input": 900, "output": 120, "cache_read": 50, "cache_write": 0}}]
    llm._report("tagger", "claude-x", SimpleNamespace(**{**vars(msg), "stop_reason": "refusal"}), 5, None)
    assert sent[1]["email"] is None and sent[1]["ok"] is False and "secret" not in repr(sent)


def test_app_hub_report_never_raises_and_is_off_without_a_bus(monkeypatch):
    from recipeagent import apphub_usage, llm

    monkeypatch.setattr(apphub_usage, "BUS", "")
    monkeypatch.setattr(apphub_usage, "_events", lambda: (_ for _ in ()).throw(AssertionError("no call")))
    apphub_usage.report(app="recipeagent", model="m")              # no bus configured: nothing sent
    llm._report("tagger", "m", object(), 1, "nobody")              # malformed message: logged, not raised
