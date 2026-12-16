"""Phase 8: healthagent integration — who sees nutrition, per-version cache, Log as meal / Save as usual meal
(proposals only), and healthagent's recipes.search. healthagent is an in-memory twin checked against the shared
contract. Synthetic emails only."""

import json
from pathlib import Path

import pytest

from recipeagent import contract, health
from recipeagent.domain import cookbooks, nutrition, ratings, recipes, schema
from recipeagent.domain.errors import Busy, Forbidden
from recipeagent.handlers import integrations, web_api

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())


class Twin:
    """healthagent as the contract describes it."""

    def __init__(self, linked=()):
        self.linked = set(linked)
        self.calls, self.proposals, self.estimates = [], {}, {}
        self.expire_next = False

    def __call__(self, req):
        contract.validate(req["op"], "request", req)
        self.calls.append(req)
        if req["email"] not in self.linked:
            out = {"ok": True, "linked": False} if req["op"] == "link.status" else {"ok": False, "error": "not_linked"}
        elif req["op"] == "link.status":
            out = {"ok": True, "linked": True}
        elif req["op"] == "nutrition.estimate":
            r = req["recipe"]
            ref = f"ref{len(self.estimates):029d}"
            self.estimates[ref] = r
            ings = [{"id": i["id"], "status": "counted" if i.get("qty") is not None else "no_amount"} for i in r["ingredients"]]
            partial = any(i["status"] != "counted" for i in ings)
            out = {"ok": True, "estimate_ref": ref, "servings": r["servings"],
                   "per_serving": {"energy_kcal": {"value": 2000 / r["servings"], "low": None, "high": None, "unit": "kcal",
                                                   "complete": not partial}},
                   "coverage": {"complete": [] if partial else ["energy_kcal"], "partial": ["energy_kcal"] if partial else [],
                                "missing": ["fiber_g"]}, "ingredients": ings}
        elif self.expire_next:
            self.expire_next = False
            out = {"ok": False, "error": "estimate_expired"}
        else:
            if req["estimate_ref"] not in self.estimates:
                out = {"ok": False, "error": "estimate_expired"}
            else:
                replay = req["request_id"] in self.proposals
                self.proposals.setdefault(req["request_id"], req)
                out = {"ok": True, "proposal_id": f"p{len(self.proposals)}", "where": "slack",
                       **({"replayed": True} if replay else {})}
        if out.get("ok"):
            contract.validate(req["op"], "response", out)
        return out


@pytest.fixture
def twin(monkeypatch):
    t = Twin(linked={"alex@example.test"})
    monkeypatch.setattr(health, "FAKE", t)
    return t


def base_doc():
    doc = schema.normalize(json.loads(json.dumps(DRAFT["recipes"][0])), SOURCE)
    doc["servings"] = {"value": 16, "prov": "stated"}
    return doc


def add(p, doc=None, cbid=None):
    return recipes.create(p, cbid or cookbooks.list_for(p["pid"])[0]["cbid"], doc or base_doc(),
                          {"kind": "url", "url": "https://example.test/b", "site": "example.test"})["rid"]


def _ev(p, method, path, body=None, q=None):
    claims = {"sub": p["sub"], "email": p["email"], "email_verified": "true"}
    return {"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": claims}}},
            "rawPath": path, "body": json.dumps(body or {}), "queryStringParameters": q}


def get(p, rid):
    r = web_api.handler(_ev(p, "GET", f"/api/recipes/{rid}"), None)
    assert r["statusCode"] == 200, r["body"]
    return json.loads(r["body"])


def test_only_linked_people_see_nutrition_and_unlinked_answers_are_rechecked_soon(twin, sign_in, monkeypatch):
    alex, bo = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(alex, "Family")["cbid"]
    rid = add(alex, cbid=cb)
    cookbooks.share(alex, cb, "bo@example.test", "viewer")
    assert get(bo, rid)["nutrition"] is None
    n = get(alex, rid)["nutrition"]
    assert n["status"] == "ready" and n["per_serving"]["energy_kcal"]["value"] == pytest.approx(2000 / 16)
    assert json.loads(web_api.handler(_ev(alex, "GET", "/api/me"), None)["body"])["health"] == {"linked": True}
    twin.linked.add("bo@example.test")                  # Bo opts in: cached "not linked" expires in minutes
    assert get(bo, rid)["nutrition"] is None
    t0 = nutrition.time.time()
    monkeypatch.setattr(nutrition.time, "time", lambda: t0 + nutrition.UNLINKED_CACHE_S + 1)
    assert get(bo, rid)["nutrition"]["status"] == "ready"


def test_off_when_not_configured(sign_in, monkeypatch):
    monkeypatch.setattr(health, "FAKE", None)
    monkeypatch.delenv("HEALTH_FUNCTION", raising=False)
    alex = sign_in("Alex")
    assert get(alex, add(alex))["nutrition"] is None


def test_estimate_is_once_per_version_and_redone_after_a_correction(twin, sign_in):
    alex = sign_in("Alex")
    rid = add(alex)
    get(alex, rid)
    get(alex, rid)
    est = [c for c in twin.calls if c["op"] == "nutrition.estimate"]
    assert len(est) == 1
    sent = est[0]["recipe"]
    assert sent["servings"] == 16 and all(set(i) <= {"id", "item", "text", "qty", "qty_max", "unit", "grams"}
                                          for i in sent["ingredients"])
    r = recipes.get(alex, rid)
    recipes.correct(alex, rid, {"field": "servings", "value": 8}, r["version"]["revision"])
    n = get(alex, rid)["nutrition"]
    assert len([c for c in twin.calls if c["op"] == "nutrition.estimate"]) == 2
    assert n["per_serving"]["energy_kcal"]["value"] == pytest.approx(250)


def test_uncounted_ingredients_are_listed_and_totals_partial(twin, sign_in):
    alex = sign_in("Alex")
    doc = base_doc()
    doc["ingredients"][0] |= {"qty": None, "amount": "not_given"}
    n = get(alex, add(alex, doc))["nutrition"]
    assert n["per_serving"]["energy_kcal"]["complete"] is False
    assert n["not_counted"] == [{"item": doc["ingredients"][0]["item"], "why": "no amount"}]


def test_no_servings_means_no_estimate(twin, sign_in):
    alex = sign_in("Alex")
    doc = base_doc()
    doc["servings"] = {"value": None, "prov": "missing"}
    assert get(alex, add(alex, doc))["nutrition"] == {"status": "no_servings"}
    assert not [c for c in twin.calls if c["op"] == "nutrition.estimate"]


def test_log_as_meal_only_proposes_and_replays_are_safe(twin, sign_in):
    alex = sign_in("Alex")
    rid = add(alex)
    get(alex, rid)
    body = {"servings": 1.5, "request_id": "abcdef123456"}
    r = web_api.handler(_ev(alex, "POST", f"/api/recipes/{rid}/log-meal", body), None)
    assert r["statusCode"] == 200 and json.loads(r["body"]) == {"where": "slack", "replayed": False}
    again = json.loads(web_api.handler(_ev(alex, "POST", f"/api/recipes/{rid}/log-meal", body), None)["body"])
    assert again["replayed"] is True and len(twin.proposals) == 1
    req = twin.proposals["abcdef123456"]
    assert req["servings_eaten"] == 1.5 and req["url"].endswith(f"/recipes/{rid}") and req["title"]
    bad = web_api.handler(_ev(alex, "POST", f"/api/recipes/{rid}/log-meal", {"servings": 0}), None)
    assert bad["statusCode"] == 400
    s = web_api.handler(_ev(alex, "POST", f"/api/recipes/{rid}/save-meal", {}), None)
    assert s["statusCode"] == 200 and "servings_eaten" not in [*twin.proposals.values()][-1]


def test_expired_estimate_is_refreshed_and_unlinked_people_are_refused(twin, sign_in):
    alex, bo = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(alex, "Family")["cbid"]
    rid = add(alex, cbid=cb)
    get(alex, rid)
    twin.expire_next = True
    with pytest.raises(Busy, match="fresh estimate"):
        nutrition.log_meal(alex, rid, None, 1)
    assert len([c for c in twin.calls if c["op"] == "nutrition.estimate"]) == 2
    assert nutrition.log_meal(alex, rid, None, 1)["where"] == "slack"
    cookbooks.share(alex, cb, "bo@example.test", "viewer")
    with pytest.raises(Forbidden):
        nutrition.log_meal(bo, rid, None, 1)


def test_recipes_search_returns_only_what_the_person_sees_and_nothing_personal(twin, sign_in):
    alex, bo = sign_in("Alex"), sign_in("Bo")
    rid = add(alex)
    add(bo)
    ratings.rate(alex, rid, alex["pid"], "awesome")
    get(alex, rid)                                                       # nutrition cached for main
    out = integrations.handler({"op": "recipes.search", "email": "alex@example.test", "request_id": "req-00000001",
                                "query": "brownies"}, None)
    contract.validate("recipes.search", "response", out)
    assert [r["rid"] for r in out["results"]] == [rid]
    hit = out["results"][0]
    assert hit["per_serving"]["energy_kcal"]["value"] == pytest.approx(125) and hit["servings"] == 16
    assert "awesome" not in json.dumps(out) and "Alex" not in json.dumps(out)
    nobody = integrations.handler({"op": "recipes.search", "email": "stranger@example.test",
                                   "request_id": "req-00000002", "query": ""}, None)
    assert nobody == {"ok": False, "error": "not_linked"}
    assert integrations.handler({"op": "recipes.delete", "email": "a@example.test"}, None)["error"] == "bad_request"
    extra = integrations.handler({"op": "recipes.search", "email": "alex@example.test", "request_id": "req-00000003",
                                  "query": "x", "ratings": True}, None)
    assert extra["error"] == "bad_request"


def test_contract_file_is_the_shared_one():
    c = contract.contract()
    assert c["version"] == 1 and set(c["ops"]) == {"link.status", "nutrition.estimate", "meal.propose",
                                                    "saved_meal.propose", "recipes.search"}
    sibling = Path(__file__).resolve().parents[2] / "cholesterol-app/src/healthagent/config/recipeagent_contract.json"
    if sibling.exists():                                  # both repos checked out side by side: must be identical
        assert json.loads(sibling.read_text()) == c
