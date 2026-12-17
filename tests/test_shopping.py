"""Online grocery cart (domain/shopping.py) against a fake Kroger: linking, stores, picks, pack math, adding."""

import json
import time
from urllib.parse import parse_qs, urlparse

import pytest

from recipeagent import db, kroger, llm
from recipeagent.domain import cookbooks, grocery, recipes, schema, shopping
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.handlers import web_api


def _prod(upc, desc, size, brand="Kroger", pickup=True, stock="HIGH"):
    return {"upc": upc, "productId": upc, "brand": brand, "description": desc,
            "images": [{"featured": True, "sizes": [{"size": "thumbnail", "url": f"https://img.example.test/{upc}"}]}],
            "items": [{"size": size, "soldBy": "UNIT", "price": {"regular": 1.99},
                       "fulfillment": {"curbside": pickup}, "inventory": {"stockLevel": stock}}]}


CATALOG = {
    "kidney beans": [_prod("9000000005", "Light Red Kidney Beans", "15.5 oz", stock="TEMPORARILY_OUT_OF_STOCK"),
                     _prod("9000000006", "Dark Red Kidney Beans", "15.5 oz", brand="Bush's Best")],
    "diced tomatoes": [_prod("9000000002", "Petite Diced Tomatoes", "14.5 oz")],
    "ground beef": [_prod("9000000003", "80% Lean Ground Beef", "1 lb")],
    "onion": [_prod("9000000001", "Jumbo Yellow Onions", "1 ct", brand="Fresh")],
    "salt": [_prod("9000000004", "Iodized Salt", "26 oz")],
}


class FakeKroger:
    def __init__(self):
        self.carts: list[tuple[str, list]] = []
        self.codes = {"good-code": "user-token"}
        self.refresh_ok = True

    def __call__(self, method, path, *, form=None, body=None, auth=""):
        if path == "/connect/oauth2/token":
            assert auth.startswith("Basic ")
            g = form["grant_type"]
            if g == "client_credentials":
                return 200, {"access_token": "app-token", "expires_in": 1800}
            if g == "authorization_code":
                if form["code"] not in self.codes:
                    return 400, {}
                return 200, {"access_token": self.codes[form["code"]], "refresh_token": "r1", "expires_in": 1800}
            if g == "refresh_token":
                return (200, {"access_token": "fresh-token", "refresh_token": "r2", "expires_in": 1800}) \
                    if self.refresh_ok else (400, {})
        url = urlparse(path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/locations":
            assert auth == "Bearer app-token"
            return 200, {"data": [
                {"locationId": "53400868", "chain": "PICK N SAVE", "name": "Pick n Save East", "address": {"city": "Milwaukee"}},
                {"locationId": "53400371", "chain": "METRO MARKET", "name": "Metro Market Van Buren",
                 "address": {"addressLine1": "1 Main St", "city": "Milwaukee", "state": "WI"}}]}
        if url.path.startswith("/locations/"):
            lid = url.path.rsplit("/", 1)[1]
            return 200, {"data": {"locationId": lid, "chain": "METRO MARKET", "name": "Metro Market Van Buren",
                                  "address": {"city": "Milwaukee"}}}
        if url.path == "/products":
            assert q["filter.locationId"] == "53400371"
            term = q["filter.term"].lower()
            return 200, {"data": next((v for k, v in CATALOG.items() if k in term), [])}
        if url.path.startswith("/products/"):
            upc = url.path.rsplit("/", 1)[1]
            hit = [p for v in CATALOG.values() for p in v if p["upc"] == upc]
            return (200, {"data": hit[0]}) if hit else (404, {})
        if url.path == "/cart/add":
            self.carts.append((auth, body["items"]))
            return 204, {}
        return 404, {}


@pytest.fixture
def fake(monkeypatch):
    f = FakeKroger()
    monkeypatch.setattr(kroger, "FAKE", f)
    kroger._app.update(token="", until=0.0)
    return f


LINES = [("2 lb ground beef", 2, "lb", "ground beef", "meat & seafood"), ("1 medium onion", 1, "medium", "onion", "produce"),
         ("2 cans kidney beans", 2, "cans", "kidney beans", "canned & jarred"),
         ("28 oz diced tomatoes", 28, "oz", "diced tomatoes", "canned & jarred"),
         ("2 tsp salt", 2, "tsp", "salt", "spices"), ("1 cup water", 1, "cup", "water", "other")]
SOURCE = "Chili\n" + "\n".join(x[0] for x in LINES) + "\nCook everything together."


def chili():
    none_t = {"min": None, "max": None, "prov": "missing", "evidence": None}
    draft = {"title": "Chili", "summary": None, "servings": {"value": None, "text": None, "prov": "missing", "evidence": None},
             "times": {"prep": none_t, "cook": none_t, "total": none_t}, "equipment": [],
             "ingredients": [{"id": f"i{n}", "text": t, "qty": q, "qty_max": None, "unit": u, "item": it, "note": None,
                              "amount": "stated", "metric_qty": None, "metric_unit": None, "group": None, "aisle": a}
                             for n, (t, q, u, it, a) in enumerate(LINES, 1)],
             "steps": [{"id": "s1", "kind": "step", "action": "Cook", "detail": "Cook everything together.",
                        "inputs": [f"i{n}" for n in range(1, len(LINES) + 1)], "temp_f": None, "temp_c": None,
                        "time_min": None, "time_max": None}],
             "instructions": ["Cook everything together."], "notes": [], "creator": {"name": None, "handle": None},
             "questions": []}
    return schema.normalize(draft, SOURCE)


def _linked(sign_in, fake, name="Alex"):
    p = sign_in(name)
    url = shopping.connect_url(p)
    state = parse_qs(urlparse(url).query)["state"][0]
    shopping.finish(p, "good-code", state)
    shopping.set_store(p, "53400371")
    return p


def _recipe(p):
    cb = cookbooks.list_for(p["pid"])[0]["cbid"]
    rid = recipes.create(p, cb, chili(), {"kind": "text"})["rid"]
    return rid, recipes.get(p, rid)["doc"]


# ── pack math (code, never the model) ───────────────────────────────────────

@pytest.mark.parametrize("qty,unit,item,size,want", [
    (2, "cans", "kidney beans", "15.5 oz", 2),          # whole cans
    (28, "oz", "diced tomatoes", "14.5 oz", 2),         # 28 ÷ 14.5 → 2
    (30, "oz", "diced tomatoes", "14.5 oz", 3),
    (2, "lb", "ground beef", "1 lb", 2),
    (1.5, "lb", "ground beef", "1 lb", 2),
    (2, "lb", "ground beef", "8 ct / 30.4 ounce", 2),   # the weight, not the piece count
    (12, None, "eggs", "12 ct / 24 oz", 1),
    (2, "cups", "chicken broth", "32 fl oz", 1),
    (6, "cups", "chicken broth", "32 fl oz", 2),
    (4, "cloves", "garlic", "1 ct", 1),                 # parts of one thing
    (4, None, "garlic cloves", "1 ct", 1),
    (2, "tsp", "ground cumin", "1.62 oz", 1),           # a jar covers it
    (2, "medium", "tomatoes", "1 ct", 2),               # each
    (2, "medium", "tomatoes", "1 lb", 1),               # a pound covers two
    (4, "medium", "carrots", "2 lb", 1),                # one bag of carrots
    (3, None, "limes", "", 3),
    (6, None, "eggs", "12 ct", 1),
    (14, None, "eggs", "12 ct", 2),
    (None, None, "fresh cilantro", "1 bunch", 1),
    (100, "cans", "beans", "15 oz", 12),                # capped
])
def test_packs(qty, unit, item, size, want):
    assert shopping.packs(qty, unit, item, size) == want


def test_pick_prefers_remembered_then_available_named_product():
    cands = [kroger._product(p) for p in CATALOG["kidney beans"]]
    assert shopping.pick("kidney beans", cands) == 1                     # first one is out of stock
    assert shopping.pick("kidney beans", cands, remembered="9000000006") == 1
    assert shopping.pick("kidney beans", [cands[0]]) == -1
    two = [kroger._product(_prod("1", "Black Beans", "15 oz")), kroger._product(_prod("2", "Kidney Beans", "15 oz"))]
    assert shopping.pick("kidney beans", two) == 1                       # names the item over first result
    cheese = [kroger._product(_prod("3", "Parmigiano Reggiano Cheese Wedge", "1 lb"))]
    assert shopping.pick("lime wedges", cheese) == -1                    # nothing fits: the person chooses
    tom = [kroger._product(_prod("5", "Fresh Roma Tomato", "1 lb"))]
    assert shopping.pick("medium tomatoes", tom) == 0                    # tomatoes ↔ tomato
    yog = [kroger._product(_prod("4", "Whole Milk Probiotic Yogurt", "32 oz"))]
    assert shopping.pick("plain yogurt", yog) == 0


@pytest.mark.parametrize("item,term", [("lime wedges", "lime"), ("garbanzo beans or chickpeas", "garbanzo beans"),
                                       ("garlic cloves", "garlic"), ("tomatoes (about 2)", "tomatoes"),
                                       ("fresh cilantro", "fresh cilantro"), ("medium onion", "yellow onion"), ("red onion", "red onion"),
                                       ("large ripe tomatoes", "tomatoes")])
def test_search_term(item, term):
    assert shopping._term(item) == term


# ── linking ─────────────────────────────────────────────────────────────────

def test_not_configured_hides_it(sign_in, monkeypatch):
    monkeypatch.setattr(kroger, "FAKE", None)
    monkeypatch.setattr(kroger, "_creds", lambda: (_ for _ in ()).throw(KeyError("kroger-oauth")))
    p = sign_in("Alex")
    assert shopping.status(p) == {"available": False, "linked": False, "store": None}
    with pytest.raises(NotFound):
        shopping.connect_url(p)


def test_connect_state_is_single_use_and_only_for_who_started_it(sign_in, fake):
    a, b = sign_in("Alex"), sign_in("Bo")
    url = shopping.connect_url(a)
    q = parse_qs(urlparse(url).query)
    assert q["redirect_uri"] == ["https://recipes.claytondavis.dev/connect/kroger"]
    assert "cart.basic:write" in q["scope"][0]
    with pytest.raises(Forbidden):
        shopping.finish(b, "good-code", q["state"][0])                  # someone else's link
    with pytest.raises(Forbidden):
        shopping.finish(a, "good-code", q["state"][0])                  # already used up
    state = parse_qs(urlparse(shopping.connect_url(a)).query)["state"][0]
    with pytest.raises(Invalid):
        shopping.finish(a, "bad-code", state)
    state = parse_qs(urlparse(shopping.connect_url(a)).query)["state"][0]
    row = db.events().get(f"KROGER#{state}", "STATE")
    db.events().put({**row, "until": int(time.time()) - 1})
    with pytest.raises(Forbidden):
        shopping.finish(a, "good-code", state)                          # expired
    state = parse_qs(urlparse(shopping.connect_url(a)).query)["state"][0]
    s = shopping.finish(a, "good-code", state)
    assert s["linked"] and s["store"] is None and not shopping.status(b)["linked"]


def test_stores_metro_market_first_and_store_is_saved(sign_in, fake):
    p = sign_in("Alex")
    with pytest.raises(Forbidden):
        shopping.stores(p, "53202")                                      # connect first
    state = parse_qs(urlparse(shopping.connect_url(p)).query)["state"][0]
    shopping.finish(p, "good-code", state)
    with pytest.raises(Invalid):
        shopping.stores(p, "5320")
    found = shopping.stores(p, "53202")
    assert [s["chain"] for s in found] == ["METRO MARKET", "PICK N SAVE"]
    s = shopping.set_store(p, "53400371")
    assert s["store"]["name"] == "Metro Market Van Buren" and s["cart_url"] == "https://www.metromarket.net/cart"
    assert shopping.unlink(p)["linked"] is False


# ── matching and adding ─────────────────────────────────────────────────────

def test_match_picks_products_and_quantities_and_skips_checked_and_water(sign_in, fake):
    p = _linked(sign_in, fake)
    rid, doc = _recipe(p)
    onion_key = next(i["key"] for g in grocery.build(doc) for i in g["items"] if i["item"] == "onion")
    grocery.check(p, rid, onion_key, True)
    out = shopping.match(p, rid, doc, scale=1, system="us")
    items = {i["item"]: i for i in out["items"]}
    assert "onion" not in items and "water" not in items
    beans = items["kidney beans"]
    assert beans["products"][beans["pick"]]["upc"] == "9000000006" and beans["products"][beans["pick"]]["quantity"] == 2
    tom = items["diced tomatoes"]
    assert tom["products"][tom["pick"]]["quantity"] == 2
    beef = items["ground beef"]
    assert beef["products"][beef["pick"]]["quantity"] == 2
    assert items["salt"]["have"] is True and beans["have"] is False
    big = shopping.match(p, rid, doc, scale=2, system="us")
    assert next(i for i in big["items"] if i["item"] == "kidney beans")["products"][1]["quantity"] == 4


def test_add_sends_pickup_to_the_persons_cart_and_household_remembers(sign_in, fake):
    p = _linked(sign_in, fake)
    rid, doc = _recipe(p)
    out = shopping.match(p, rid, doc, scale=1, system="us")
    beans = next(i for i in out["items"] if i["item"] == "kidney beans")
    res = shopping.add(p, [{"key": beans["key"], "upc": "9000000005", "quantity": 2,
                            "description": "Light Red Kidney Beans", "size": "15.5 oz"}])
    assert res == {"added": 1, "units": 2, "cart_url": "https://www.metromarket.net/cart"}
    assert fake.carts == [("Bearer user-token", [{"upc": "9000000005", "quantity": 2, "modality": "PICKUP"}])]
    # next time the household's choice is suggested (even though it's out of stock, it's still offered first)
    again = next(i for i in shopping.match(p, rid, doc, scale=1, system="us")["items"] if i["item"] == "kidney beans")
    assert again["products"][0]["upc"] == "9000000005"
    with pytest.raises(Invalid):
        shopping.add(p, [{"upc": "abc", "quantity": 1}])
    with pytest.raises(Invalid):
        shopping.add(p, [{"upc": "9000000005", "quantity": 99}])
    with pytest.raises(Invalid):
        shopping.add(p, [])


def test_expired_token_refreshes_and_a_refused_refresh_unlinks(sign_in, fake):
    p = _linked(sign_in, fake)
    link = db.data().get(f"PERSON#{p['pid']}", "KROGER")
    db.data().put({**link, "until": 0})
    shopping.add(p, [{"upc": "9000000005", "quantity": 1}])
    assert fake.carts[-1][0] == "Bearer fresh-token"
    assert db.data().get(f"PERSON#{p['pid']}", "KROGER")["refresh_token"] == "r2"
    db.data().put({**db.data().get(f"PERSON#{p['pid']}", "KROGER"), "until": 0})
    fake.refresh_ok = False
    with pytest.raises(Forbidden):
        shopping.add(p, [{"upc": "9000000005", "quantity": 1}])
    assert not shopping.status(p)["linked"]


def test_match_needs_a_store_and_recipe_access(sign_in, fake):
    p = sign_in("Alex")
    state = parse_qs(urlparse(shopping.connect_url(p)).query)["state"][0]
    shopping.finish(p, "good-code", state)
    rid, doc = _recipe(p)
    with pytest.raises(Invalid):
        shopping.match(p, rid, doc, scale=1, system="us")                # no store yet
    stranger = _linked(sign_in, fake, "Sam")
    with pytest.raises(NotFound):
        shopping.match(stranger, rid, doc, scale=1, system="us")


def test_routes(sign_in, fake):
    p = sign_in("Alex")

    def call(method, path, body=None, q=None):
        claims = {"sub": p["sub"], "email": p["email"], "email_verified": "true"}
        r = web_api.handler({"requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": claims}}},
                             "rawPath": path, "body": json.dumps(body or {}), "queryStringParameters": q}, None)
        return r["statusCode"], json.loads(r["body"])

    assert call("GET", "/api/shop")[1]["linked"] is False
    s, b = call("POST", "/api/shop/connect")
    state = parse_qs(urlparse(b["url"]).query)["state"][0]
    assert call("POST", "/api/shop/finish", {"code": "good-code", "state": state})[1]["linked"] is True
    assert call("GET", "/api/shop/stores", q={"zip": "53202"})[1]["stores"][0]["id"] == "53400371"
    assert call("PUT", "/api/shop/store", {"id": "53400371"})[1]["store"]["chain"] == "METRO MARKET"
    rid, _ = _recipe(p)
    s, b = call("POST", f"/api/recipes/{rid}/shop", q={"scale": "1"})
    assert s == 200 and b["items"]
    s, b = call("POST", "/api/shop/cart", {"items": [{"upc": "9000000005", "quantity": 1}]})
    assert s == 200 and b["added"] == 1
    assert call("DELETE", "/api/shop")[1]["linked"] is False


def test_model_picks_among_available_products_and_code_checks_the_answer(sign_in, fake, monkeypatch):
    p = _linked(sign_in, fake)
    rid, doc = _recipe(p)
    seen = {}

    def shopper(role, system, content):
        text = content[0]["text"]
        seen["text"] = text
        lines = [ln for ln in text.splitlines() if ". Recipe line:" in ln]
        n = {name: int(ln.split(".")[0]) for ln in lines for name in ("kidney beans", "ground beef", "diced tomatoes")
             if ln.endswith(name)}
        return {"picks": [{"item": n["kidney beans"], "choice": 1, "reason": "plain kidney beans"},
                          {"item": n["ground beef"], "choice": 0, "reason": "none fit"},
                          {"item": n["diced tomatoes"], "choice": 9, "reason": "out of range"},
                          {"item": 99, "choice": 1, "reason": "no such line"}]}

    monkeypatch.setitem(llm.FAKE_ROLES, "shopper", shopper)
    out = {i["item"]: i for i in shopping.match(p, rid, doc, scale=1, system="us")["items"]}
    beans = out["kidney beans"]
    assert beans["products"][beans["pick"]]["upc"] == "9000000006" and beans["by"] == "ai"   # only the in-stock one was offered
    assert "Light Red Kidney Beans" not in seen["text"]                    # out of stock: never shown to the model
    assert out["ground beef"]["pick"] == -1                                # the model said none fit: the person chooses
    tom = out["diced tomatoes"]
    assert tom["pick"] == 0 and "by" not in tom                            # bad answer ignored: code pick stands
    assert "water" not in seen["text"]


def test_remembered_picks_skip_the_model(sign_in, fake, monkeypatch):
    p = _linked(sign_in, fake)
    rid, doc = _recipe(p)
    beans = next(i for i in shopping.match(p, rid, doc, scale=1, system="us")["items"] if i["item"] == "kidney beans")
    shopping.add(p, [{"key": beans["key"], "upc": "9000000006", "quantity": 2}])
    asked = []
    monkeypatch.setitem(llm.FAKE_ROLES, "shopper", lambda r, s, c: asked.append(c[0]["text"]) or {"picks": []})
    shopping.match(p, rid, doc, scale=1, system="us")
    assert "kidney beans" not in asked[0] and "ground beef" in asked[0]
