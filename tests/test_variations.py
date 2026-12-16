"""Phase 6: feedback → suggested variations (diffs applied by code) → versions; house preferences."""

import json
from pathlib import Path

import pytest

from recipeagent import llm, usage
from recipeagent.domain import cookbooks, people, preferences, ratings, recipes, schema, table, variations
from recipeagent.domain.errors import Forbidden, Invalid
from recipeagent.handlers import web_api

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())
Z = {"target": "", "step": "", "inputs": [], "qty": 0, "qty_max": 0, "unit": "", "item": "", "note": "",
     "amount": "stated", "aisle": "other", "action": "", "detail": "", "time_min": 0, "temp_f": 0, "reason": ""}


def op(kind, **kw):
    return {**Z, "op": kind, **kw}


def base_doc():
    return schema.normalize(json.loads(json.dumps(DRAFT["recipes"][0])), SOURCE)


def mine(p):
    return cookbooks.list_for(p["pid"])[0]["cbid"]


def add(p, cbid=None):
    return recipes.create(p, cbid or mine(p), base_doc(), {"kind": "text"})["rid"]


LESS_VANILLA = {"summary": "Less vanilla, pinch of cinnamon",
                "changes": [op("change_ingredient", target="i3", qty=0.125, reason="Vanilla was taking over."),
                            op("add_ingredient", item="ground cinnamon", qty=0.125, unit="tsp", aisle="spices",
                               step="s2", reason="A little warmth.")],
                "preference": {"statement": "finds vanilla strong", "items": ["vanilla"]}}


@pytest.fixture
def model(monkeypatch):
    calls, replies = [], []

    def fake(role, system, content):
        calls.append(content[0]["text"])
        return json.loads(json.dumps(replies.pop(0) if replies else LESS_VANILLA))

    monkeypatch.setitem(llm.FAKE_ROLES, "variation", fake)
    return calls, replies


def layout_ok(doc):
    t = table.layout(doc)
    return not t["issues"] and table.coverage_ok(t)


# ── the diff is applied by code ─────────────────────────────────────────────

def test_apply_changes_keeps_the_table_valid_and_labels_from_values():
    base = base_doc()
    doc, applied, dropped = variations.apply(base, [
        op("change_ingredient", target="i3", qty=0.125, reason="less"),
        op("add_ingredient", item="nutmeg", qty=0.125, unit="tsp", step="s2"),
        op("remove_ingredient", target="i4"),
        op("add_step", action="Toast flour", detail="Toast the flour in a dry pan.", inputs=["i6"], step="s4"),
        op("change_step", target="p1", temp_f=325, detail="Preheat the oven to 325°F."),
        op("change_ingredient", target="nope", qty=1),
        op("change_ingredient", target="i9", qty=0.25),             # same as before: not a change
    ])
    assert [a["label"] for a in applied] == ["1/4 tsp vanilla extract → 1/8 tsp", "Add 1/8 tsp nutmeg",
                                             "Remove 1 shot fresh brewed espresso, or very strong coffee",
                                             "New step: Toast flour", "Change step “Butter and flour an 8x8-in pan”"]
    assert [d["i"] for d in dropped] == [5, 6]
    assert layout_ok(doc)
    s2 = next(s for s in doc["steps"] if s["id"] == "s2")
    assert "i4" not in s2["inputs"] and "v1" in s2["inputs"]
    s4 = next(s for s in doc["steps"] if s["id"] == "s4")
    assert "vs1" in s4["inputs"] and "i6" not in s4["inputs"]
    nutmeg = next(i for i in doc["ingredients"] if i["item"] == "nutmeg")
    assert nutmeg["prov"] == "variation" and nutmeg["metric"]["unit"] == "ml"     # metric derived by code
    assert next(s for s in doc["steps"] if s["id"] == "p1")["temp"]["c"] == 165
    assert doc["instructions"] == []
    assert base["ingredients"][2]["qty"] == 0.25                                   # base untouched


def test_removing_a_steps_only_ingredient_removes_the_step_and_rewires():
    doc, _, _ = variations.apply(base_doc(), [op("remove_ingredient", target="i1")])   # s1 = melt butter
    assert "s1" not in [s["id"] for s in doc["steps"]]
    assert "s1" not in next(s for s in doc["steps"] if s["id"] == "s2")["inputs"]
    doc, _, _ = variations.apply(base_doc(), [op("remove_step", target="s3")])
    s4 = next(s for s in doc["steps"] if s["id"] == "s4")
    assert s4["inputs"][:2] == ["s2", "i5"] and layout_ok(doc)


# ── owner feedback → draft → accept ─────────────────────────────────────────

def test_owner_feedback_drafts_and_accepting_makes_main(sign_in, model):
    calls, _ = model
    a = sign_in("Alex")
    rid = add(a)
    kid = people.add_family(a, "Mia")
    ratings.rate(a, rid, kid["pid"], "good")
    out = variations.leave_feedback(a, rid, "way too much vanilla")
    p = out["proposal"]
    assert p["status"] == "drafting"                          # inline locally; status read back below
    p = variations.get_proposal(a, rid, p["propid"])
    assert p["status"] == "ready" and p["summary"] == "Less vanilla, pinch of cinnamon"
    assert "i3: 1/4 tsp vanilla extract" in calls[0] and "way too much vanilla" in calls[0]
    fb = variations.feedback_for(a, rid)[0]
    assert fb["status"] == "proposed" and fb["pref"]["statement"] == "finds vanilla strong"

    acc = variations.accept(a, rid, p["propid"], skip=[1])     # untick the cinnamon: that's the "edit"
    assert acc["n"] == 2 and [c["label"] for c in acc["changes"]] == ["1/4 tsp vanilla extract → 1/8 tsp"]
    r = recipes.get(a, rid)
    assert r["version"]["n"] == 2 and r["version"]["main"] and r["meta"]["versions"] == 2
    assert next(i for i in r["doc"]["ingredients"] if i["id"] == "i3")["qty"] == 0.125
    assert r["ratings"] == []                                  # each version has its own ratings
    assert recipes.get(a, rid, 1)["ratings"][0]["name"] == "Mia"
    vs = variations.versions(a, rid)
    assert [(v["n"], v["main"]) for v in vs] == [(2, True), (1, False)] and vs[1]["summary"] == "Original import"
    entry = recipes.list_in(a, mine(a))[0]
    assert entry["ratings"] == []
    with pytest.raises(Invalid):
        variations.accept(a, rid, p["propid"])


def test_pin_keeps_an_older_version_main_until_the_next_accept(sign_in, model):
    a = sign_in("Alex")
    rid = add(a)
    p = variations.leave_feedback(a, rid, "too much vanilla")["proposal"]
    variations.accept(a, rid, p["propid"])
    variations.pin(a, rid, 1)
    m = recipes.get(a, rid)["meta"]
    assert m["main"] == 1 and m["pinned"]
    p = variations.leave_feedback(a, rid, "still too much vanilla", n=1)["proposal"]
    assert variations.accept(a, rid, p["propid"])["n"] == 3
    assert recipes.get(a, rid)["meta"]["main"] == 3


def test_feedback_that_needs_no_change(sign_in, model):
    _, replies = model
    replies.append({"summary": "", "changes": [], "preference": {"statement": "", "items": []}})
    a = sign_in("Alex")
    rid = add(a)
    p = variations.leave_feedback(a, rid, "loved it, perfect as is")["proposal"]
    assert variations.get_proposal(a, rid, p["propid"])["status"] == "nothing"
    assert variations.feedback_for(a, rid)[0]["status"] == "noted"


def test_model_failure_leaves_feedback_open(sign_in, monkeypatch):
    def boom(*a):
        raise llm.ModelError("No recipe model is available to this account yet.")

    monkeypatch.setitem(llm.FAKE_ROLES, "variation", boom)
    a = sign_in("Alex")
    rid = add(a)
    p = variations.leave_feedback(a, rid, "too sweet for us")["proposal"]
    assert variations.get_proposal(a, rid, p["propid"])["status"] == "failed"
    assert variations.feedback_for(a, rid)[0]["status"] == "open"


def test_daily_draft_limit(sign_in, model, monkeypatch):
    monkeypatch.setattr(usage, "DRAFTS_PER_DAY", 1)
    a = sign_in("Alex")
    rid = add(a)
    variations.leave_feedback(a, rid, "too much vanilla")
    out = variations.leave_feedback(a, rid, "also too dense")
    assert "proposal" not in out and "suggestions today" in out["draft_error"]
    assert len(variations.feedback_for(a, rid)) == 2           # feedback is kept anyway


# ── other people's feedback, and who may do what ───────────────────────────

def test_others_feedback_goes_to_owners_inbox_and_only_owner_drafts(sign_in, model):
    calls, _ = model
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "editor")
    rid = add(a, cb)
    out = variations.leave_feedback(b, rid, "too sweet for me")
    assert "proposal" not in out and calls == []
    assert variations.unseen(a) == 1 and variations.inbox(a)[0]["by"] == "Bo"
    assert [f["text"] for f in variations.feedback_for(b, rid)] == ["too sweet for me"]
    for fn in (lambda: variations.start_draft(b, rid, fbid=out["feedback"]["fbid"]),
               lambda: variations.pin(b, rid, 1)):
        with pytest.raises(Forbidden):
            fn()
    p = variations.start_draft(a, rid, fbid=out["feedback"]["fbid"])
    with pytest.raises(Forbidden):
        variations.accept(b, rid, p["propid"])
    assert variations.proposals(b, rid) == [] and len(variations.proposals(a, rid)) == 1
    with pytest.raises(Forbidden):                              # only Bo answers Bo's preference question
        variations.answer_preference(a, rid, out["feedback"]["fbid"], "household")
    web_api._view(a, rid, {})
    assert variations.unseen(a) == 0


# ── house preferences ───────────────────────────────────────────────────────

def test_preference_needs_a_yes_and_then_only_suggests(sign_in, model):
    calls, replies = model
    a = sign_in("Alex")
    kid = people.add_family(a, "Mia")
    rid = add(a)
    fb = variations.leave_feedback(a, rid, "vanilla always tastes strong to me")["feedback"]
    assert preferences.list_for(a) == []                        # nothing saved without a yes
    other = add(a)
    assert recipes.get(a, other)["house"] == []
    saved = variations.answer_preference(a, rid, fb["fbid"], kid["pid"])
    assert saved["who"] == "Mia" and saved["items"] == ["vanilla"]
    with pytest.raises(Invalid):
        variations.answer_preference(a, rid, fb["fbid"], "household")
    house = recipes.get(a, other)["house"]
    assert house[0]["statement"] == "finds vanilla strong" and house[0]["ingredients"] == ["vanilla extract"]
    assert recipes.get(a, other)["doc"]["ingredients"][2]["qty"] == 0.25     # never applied on its own

    replies.append({"summary": "Less vanilla", "changes": [op("change_ingredient", target="i3", qty=0.125)],
                    "preference": {"statement": "", "items": []}})
    p = variations.start_draft(a, other, prefid=saved["prefid"])
    assert "finds vanilla strong (for Mia)" in calls[-1] and "vanilla extract" in calls[-1]
    variations.accept(a, other, p["propid"])
    assert recipes.get(a, other)["house"] == []                 # this version addresses it
    third = add(a)
    preferences.dismiss(a, third, saved["prefid"])
    assert recipes.get(a, third)["house"] == []


def test_preferences_stay_in_the_household(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "viewer")
    rid = add(a, cb)
    preferences.add(a, "dislikes vanilla", "vanilla", "household")
    assert recipes.get(a, rid)["house"] and recipes.get(b, rid)["house"] == []
    assert preferences.list_for(b) == []
    with pytest.raises(Invalid):
        preferences.add(a, "dislikes", "", "household")
    assert preferences.matches(["broccoli"], "broccoli florets") and not preferences.matches(["broccoli"], "rabe")


# ── web routes ──────────────────────────────────────────────────────────────

def _ev(p, method, path, body=None, q=None):
    return {"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": {
        "sub": p["sub"], "email": p["email"], "email_verified": "true"}}}},
        "rawPath": path, "body": json.dumps(body or {}), "queryStringParameters": q}


def test_web_routes(sign_in, model):
    a = sign_in("Alex")
    rid = add(a)

    def call(method, path, body=None, q=None):
        r = web_api.handler(_ev(a, method, path, body, q), None)
        return r["statusCode"], json.loads(r["body"])

    st, out = call("POST", f"/api/recipes/{rid}/feedback", {"text": "too much vanilla"})
    assert st == 200 and out["proposal"]["propid"]
    st, view = call("GET", f"/api/recipes/{rid}")
    assert view["proposals"][0]["status"] == "ready" and view["feedback"][0]["pref"]
    pv = view["proposals"][0]["propid"]
    st, view = call("POST", f"/api/recipes/{rid}/proposals/{pv}/accept", {"skip": []})
    assert st == 200 and view["version"]["n"] == 2 and view["accepted"]["n"] == 2
    st, view = call("GET", f"/api/recipes/{rid}", q={"v": "1"})
    assert view["version"]["n"] == 1 and not view["version"]["main"]
    st, view = call("PUT", f"/api/recipes/{rid}/main", {"n": 1})
    assert view["meta"]["main"] == 1
    fb = view["feedback"][0]["fbid"]
    st, out = call("POST", f"/api/recipes/{rid}/feedback/{fb}/preference", {"scope": "me"})
    assert out["preference"]["who"] == "Alex"
    st, out = call("GET", "/api/preferences")
    pf = out["preferences"][0]["prefid"]
    assert call("DELETE", f"/api/preferences/{pf}")[1]["preferences"] == []
    assert call("POST", "/api/preferences", {"statement": "no nuts", "items": ["pecans"], "scope": "household"}
                )[1]["preferences"][0]["who"] == "Household"
    assert call("GET", "/api/me")[1]["inbox_unseen"] == 0
    assert call("GET", "/api/inbox")[1] == {"inbox": []}
