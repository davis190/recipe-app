"""Phase 5: tags (AI + people), cook next, ratings and who sees them, search, dedupe, account merges."""

import json
from pathlib import Path

import pytest

from recipeagent import imports, llm, usage
from recipeagent.domain import cookbooks, dedupe, people, ratings, recipes, schema, search, tags
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.handlers import web_api

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())


def doc(title="Espresso Brownies", items=None):
    d = json.loads(json.dumps(DRAFT["recipes"][0]))
    d["title"] = title
    if items:
        d["ingredients"] = [{**d["ingredients"][0], "id": f"i{n}", "item": it, "evidence": it}
                            for n, it in enumerate(items, 1)]
        for s in d["steps"]:
            s["inputs"] = []
    return schema.normalize(d, SOURCE + " " + " ".join(items or []))


def mine(p):
    return cookbooks.list_for(p["pid"])[0]["cbid"]


def add(p, cbid=None, **kw):
    return recipes.create(p, cbid or mine(p), doc(**kw), {"kind": "text"})["rid"]


@pytest.fixture
def tagger(monkeypatch):
    calls = []

    def fake(role, system, content):
        calls.append(content[0]["text"])
        return {"tags": calls_picks.pop(0) if calls_picks else []}

    calls_picks: list = []
    monkeypatch.setitem(llm.FAKE_ROLES, "tagger", fake)
    return calls, calls_picks


# ── tags ─────────────────────────────────────────────────────────────────────

def test_tagger_reuses_existing_tags_and_adds_at_most_two_new(sign_in, tagger):
    calls, picks = tagger
    a = sign_in("Alex")
    cb = mine(a)
    for n in ("Dessert", "dinner", "side dish", "breakfast", "lunch", "soup", "salad", "snack", "drink", "bread"):
        tags.create(a, cb, n)
    rid = add(a)
    picks.append([{"name": "dessert", "existing": True, "reason": "a sweet bake"},
                  {"name": "Chocolate", "existing": False, "reason": "chocolate-forward"},
                  {"name": "coffee", "existing": False, "reason": "espresso"},
                  {"name": "baking", "existing": False, "reason": "oven"},            # 3rd new: dropped
                  {"name": "no reason", "existing": False, "reason": ""},
                  {"name": "cook next", "existing": False, "reason": "never"}])
    assert tags.autotag(rid, cb, a["pid"]) == ["dessert", "chocolate", "coffee"]
    assert "- dessert" in calls[0] and "Espresso Brownies" in calls[0]
    listed = {t["slug"]: t for t in tags.list_tags(a, cb)}
    assert listed["dessert"]["source"] == "person" and listed["chocolate"]["source"] == "ai"
    assert listed["chocolate"]["count"] == 1 and "baking" not in listed


def test_young_cookbook_may_add_up_to_four_new_tags():
    picks = [{"name": n, "existing": False, "reason": "fits"} for n in ("a1", "b2", "c3", "d4", "e5")]
    assert [n for n, _ in tags.choose({}, picks)] == ["a1", "b2", "c3", "d4"]


def test_tags_are_per_cookbook_and_retagged_on_add(sign_in, tagger):
    _, picks = tagger
    a = sign_in("Alex")
    family = cookbooks.create(a, "Family")["cbid"]
    picks.append([{"name": "dessert", "existing": False, "reason": "sweet"}])
    rid = add(a)
    tags.autotag(rid, mine(a), a["pid"])
    picks.append([{"name": "treats", "existing": False, "reason": "sweet"}])
    recipes.add_to_cookbook(a, rid, family)                        # inline locally: tags for Family
    got = {c["name"]: [t["name"] for t in c["tags"]] for c in recipes.get(a, rid)["cookbooks"]}
    assert got == {"My recipes": ["dessert"], "Family": ["treats"]}


def test_people_edit_tags_and_ai_does_not_override(sign_in, tagger):
    _, picks = tagger
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Shared")["cbid"]
    cookbooks.share(a, cb, b["email"], "viewer")
    rid = add(a, cb)
    assert [t["slug"] for t in tags.set_tags(a, cb, rid, ["Weeknight", "crock pot", "weeknight"])] == \
        ["weeknight", "crock-pot"]
    with pytest.raises(Forbidden):
        tags.set_tags(b, cb, rid, ["mine"])
    with pytest.raises(Invalid):
        tags.set_tags(a, cb, rid, ["Cook Next"])
    picks.append([{"name": "dessert", "existing": False, "reason": "x"}])
    assert tags.autotag(rid, cb, a["pid"]) == []                   # a person set the tags: hands off
    tags.create(a, cb, "slow cooker")
    tags.rename(a, cb, "crock-pot", "Slow Cooker")                 # onto an existing name → merge
    assert [t["slug"] for t in tags.list_tags(a, cb)] == ["slow-cooker", "weeknight"]
    assert [t["slug"] for t in recipes.get(a, rid)["cookbooks"][0]["tags"]] == ["weeknight", "slow-cooker"]
    tags.delete(a, cb, "weeknight")
    assert [t["slug"] for t in recipes.get(a, rid)["cookbooks"][0]["tags"]] == ["slow-cooker"]
    assert search.search(a, {"tag": "slow-cooker"})[0]["rid"] == rid


def test_tagger_skips_when_over_the_spend_cap(sign_in, tagger):
    calls, _ = tagger
    a = sign_in("Alex")
    rid = add(a)
    usage.record(a["pid"], usd=usage.USER_USD_PER_DAY)
    assert tags.autotag(rid, mine(a), a["pid"]) == [] and calls == []


def test_import_tags_and_flags_similar_recipes(sign_in, tagger, monkeypatch):
    _, picks = tagger
    a = sign_in("Alex")
    first = add(a)
    monkeypatch.setattr(llm, "FAKE", lambda *x: json.loads(json.dumps(DRAFT)))
    picks.append([{"name": "dessert", "existing": False, "reason": "sweet"}])
    job = imports.start(a, mine(a), text=SOURCE)["job"]
    out = imports.run(job["id"])
    saved = out["recipes"][0]
    assert saved["similar"] == [{"rid": first, "title": "Espresso Brownies"}]
    r = recipes.get(a, saved["rid"])
    assert r["similar"] == [{"rid": first, "title": "Espresso Brownies"}]
    assert [t["name"] for t in r["cookbooks"][0]["tags"]] == ["dessert"]
    recipes.delete(a, first)
    assert recipes.get(a, saved["rid"])["similar"] == []


def test_dedupe_compares_ingredients_and_titles():
    base = ["chicken thigh", "garlic", "soy sauce", "honey", "rice vinegar", "ginger"]
    fa, fb = dedupe.fingerprint(doc(items=base)), dedupe.fingerprint(doc(items=[*base[:5], "sesame oil"]))
    assert dedupe.similar("Honey Garlic Chicken", fa, "Sticky honey-garlic chicken thighs", fb)
    assert not dedupe.similar("Honey Garlic Chicken", fa, "Beef stew",
                              dedupe.fingerprint(doc(items=["beef", "carrot", "potato", "onion", "stock"])))
    assert not dedupe.similar("a", ["x", "y"], "a", ["x", "y"])          # too few ingredients to say


# ── cook next ────────────────────────────────────────────────────────────────

def test_cook_next_order(sign_in):
    a = sign_in("Alex")
    cb = mine(a)
    r1, r2, r3 = add(a, title="One"), add(a, title="Two"), add(a, title="Three")
    for r in (r1, r2, r3):
        tags.set_cook_next(a, cb, r, True)
    tags.set_cook_next(a, cb, r1, True)                            # idempotent: keeps its place
    assert [x["rid"] for x in search.cook_next(a, cb)] == [r1, r2, r3]
    tags.reorder(a, cb, [r3, r1])
    assert [x["rid"] for x in search.cook_next(a, cb)] == [r3, r1, r2]
    tags.set_cook_next(a, cb, r1, False)
    assert [x["rid"] for x in search.cook_next(a, cb)] == [r3, r2]
    assert recipes.get(a, r2)["cookbooks"][0]["cook_next"] is True


# ── ratings ──────────────────────────────────────────────────────────────────

def test_rate_for_yourself_and_household(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    kid = people.add_family(a, "Mia")
    rid = add(a)
    ratings.rate(a, rid, a["pid"], "awesome")
    ratings.rate(a, rid, kid["pid"], "meh")
    with pytest.raises(NotFound):
        ratings.rate(a, rid, b["pid"], "bad")                       # not in Alex's household
    with pytest.raises(NotFound):
        ratings.rate(b, rid, b["pid"], "bad")                       # Bo can't see the recipe
    with pytest.raises(Invalid):
        ratings.rate(a, rid, a["pid"], "great")
    r = recipes.get(a, rid)
    assert [(c["name"], c["value"], c.get("rated_by")) for c in r["ratings"]] == \
        [("Alex", "awesome", None), ("Mia", "meh", "Alex")]
    assert [x["name"] for x in r["raters"]] == ["Alex", "Mia"]
    ratings.rate(a, rid, kid["pid"], "good")                       # replaces
    ratings.rate(a, rid, a["pid"], None)                           # clears
    assert [(c["name"], c["value"]) for c in recipes.get(a, rid)["ratings"]] == [("Mia", "good")]


def test_who_sees_ratings(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    a_kid, b_kid = people.add_family(a, "Mia"), people.add_family(b, "Ned")
    shared = cookbooks.create(a, "Shared")["cbid"]
    cookbooks.share(a, shared, b["email"], "editor")               # Bo: family ratings hidden (default)
    rid = add(a, shared)
    ratings.rate(a, rid, a_kid["pid"], "awesome")
    ratings.rate(b, rid, b["pid"], "good")
    ratings.rate(b, rid, b_kid["pid"], "bad")
    seen = lambda who: sorted(x["name"] for x in recipes.get(who, rid)["ratings"])  # noqa: E731
    assert seen(a) == ["Bo", "Mia"]                                 # Ned hidden: Bo didn't share family ratings
    assert seen(b) == ["Bo", "Ned"]                                 # Mia hidden: Alex didn't share family ratings
    cookbooks.update_member(b, shared, b["pid"], show_family_ratings=True)
    assert seen(a) == ["Bo", "Mia", "Ned"]
    # a recipe Cy imports into his own cookbook and Alex sees via another shared cookbook
    other = cookbooks.create(c, "Cy's")["cbid"]
    cookbooks.share(c, other, a["email"], "viewer")
    rid2 = add(c, other)
    ratings.rate(c, rid2, c["pid"], "meh")
    ratings.rate(a, rid2, a["pid"], "good")
    assert sorted(x["name"] for x in recipes.get(a, rid2)["ratings"]) == ["Alex", "Cy"]
    # listing chips follow the same rules
    listed = recipes.list_in(a, shared)[0]
    assert sorted(x["name"] for x in listed["ratings"]) == ["Bo", "Mia", "Ned"]


def test_bo_sees_own_family_and_alexs_kid_only_if_shared(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    a_kid = people.add_family(a, "Mia")
    shared = cookbooks.create(a, "Shared")["cbid"]
    cookbooks.share(a, shared, b["email"], "viewer")
    rid = add(a, shared)
    ratings.rate(a, rid, a_kid["pid"], "awesome")
    assert recipes.get(b, rid)["ratings"] == []                     # Alex's membership hides family ratings
    cookbooks.update_member(a, shared, a["pid"], show_family_ratings=True)
    assert [x["name"] for x in recipes.get(b, rid)["ratings"]] == ["Mia"]


def test_merge_moves_ratings_and_recipe_ownership(sign_in):
    a = sign_in("Alex")
    kid = people.add_family(a, "Mia")
    rid = add(a)
    ratings.rate(a, rid, kid["pid"], "meh")
    solo = sign_in("Mia")                                           # Mia already had her own account …
    people.invite_login(a, kid["pid"], solo["email"])
    own = add(solo)
    ratings.rate(solo, own, solo["pid"], "awesome")
    people.accept_household_invite(solo, kid["pid"])                # … and merges into the family profile
    mia = people.require(kid["pid"])
    r = recipes.get(mia, own)
    assert r["is_owner"] and [(c["name"], c["value"]) for c in r["ratings"]] == [("Mia", "awesome")]
    assert [(c["name"], c["value"]) for c in recipes.get(a, rid)["ratings"]] == [("Mia", "meh")]


# ── search ───────────────────────────────────────────────────────────────────

def test_search_words_filters_and_visibility(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    chicken = add(a, title="Honey Garlic Chicken", items=["chicken thighs", "garlic", "honey", "soy sauce"])
    brownies = add(a)
    add(b, title="Bo's Chicken Soup", items=["chicken", "carrots", "celery", "noodles"])
    ids_ = lambda q: [r["rid"] for r in search.search(a, q)]  # noqa: E731
    assert ids_({"q": "chicken"}) == [chicken]                       # Bo's recipe is not visible to Alex
    assert ids_({"q": "garlic thigh"}) == [chicken]                  # every word, plural-insensitive
    assert ids_({"q": "espresso"}) == [brownies]                    # ingredient words
    assert ids_({"q": "coc"}) == [brownies]                         # prefix
    assert ids_({"q": "brownie"}) == [brownies]                     # singular ↔ plural
    assert ids_({"q": "chicken brownie"}) == []
    assert set(ids_({})) == {chicken, brownies}
    ratings.rate(a, chicken, a["pid"], "awesome")
    assert ids_({"rated": "any:awesome,good"}) == [chicken]
    assert ids_({"rated": f"{a['pid']}:meh"}) == []
    with pytest.raises(Invalid):
        search.search(a, {"rated": "any:great"})


def test_web_routes_for_tags_ratings_and_search(sign_in):
    a = sign_in("Alex")
    cb = mine(a)
    rid = add(a)

    def call(method, path, body=None, query=None):
        ev = {"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": {
            "sub": f"sub-{a['email']}", "email": a["email"], "email_verified": "true"}}}},
              "rawPath": path, "body": json.dumps(body) if body is not None else None, "queryStringParameters": query}
        r = web_api.handler(ev, None)
        return r["statusCode"], json.loads(r["body"])

    assert call("PUT", f"/api/cookbooks/{cb}/recipes/{rid}/tags", {"tags": ["dessert"]})[1]["tags"][0]["slug"] == "dessert"
    assert call("PATCH", f"/api/cookbooks/{cb}/tags/dessert", {"name": "sweets"})[1]["slug"] == "sweets"
    assert call("PUT", f"/api/cookbooks/{cb}/recipes/{rid}/cook-next", {"on": True})[1] == {"cook_next": True}
    assert call("GET", f"/api/cookbooks/{cb}/cook-next")[1]["recipes"][0]["rid"] == rid
    s, body = call("PUT", f"/api/recipes/{rid}/ratings/{a['pid']}", {"value": "good"})
    assert s == 200 and body["ratings"][0]["value"] == "good"
    s, body = call("GET", "/api/search", query={"q": "brownie", "tag": "sweets"})
    assert [r["rid"] for r in body["recipes"]] == [rid]
    assert body["recipes"][0]["cookbooks"][0]["tags"] == [{"slug": "sweets", "name": "sweets"}]
    s, body = call("GET", f"/api/recipes/{rid}")
    assert body["ratings"][0]["you"] and body["cookbooks"][0]["cook_next"] and body["raters"][0]["you"]
    assert call("DELETE", f"/api/cookbooks/{cb}/tags/sweets")[0] == 200
