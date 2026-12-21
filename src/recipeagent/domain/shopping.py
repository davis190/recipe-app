"""Online grocery cart (Metro Market and Kroger's other stores): link your store account, pick a store, review the
products picked for a recipe's grocery list, and add them to your cart for pickup. Checkout stays on the store's
site; the app never orders or pays.

Rules:
- Each person links their own store account (Kroger's sign-in page; the app gets a token for that person's cart).
  The sign-in `state` is single-use, expires in 15 minutes and only finishes for the person who started it.
- Picks: a product the household chose before for the same item wins. Otherwise the `shopper` model picks among
  the in-stock pickup products the store found (or none); it only ever answers a product number, which code
  checks. If the model is unavailable or over the spend cap, code picks the first product naming the item.
  Nothing is added without the review screen.
- How many to buy is code (`packs`): weight/volume needed ÷ pack size, whole counts for cans/jars/each items,
  one pack for spices and parts (cloves, sprigs). Water and ice are skipped; salt, pepper and oil start unticked.
- Items already checked off the grocery list are left out.

Items:
  data    PERSON#<pid>  KROGER          refresh_token, access_token, until, store {id, chain, name, address}, at
  data    HH#<hid>      SHOP#<item key> upc, description, size, at          (the household's remembered picks)
  events  KROGER#<state> STATE          pid, ttl
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

from recipeagent import db, kroger
from recipeagent.domain import dedupe, grocery, ids, recipes, units
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.settings import get_settings

REDIRECT_PATH = "/connect/kroger"
SKIP = {"water", "ice", "cold water", "warm water", "hot water", "boiling water", "ice water"}
HAVE = {"salt", "pepper", "black pepper", "kosher salt", "sea salt", "table salt", "salt and pepper",
        "olive oil", "vegetable oil", "canola oil", "oil", "cooking spray", "nonstick spray"}
PARTS = {"clove", "sprig", "leaf", "pinch", "dash", "slice", "stalk", "rib", "drop", "handful", "sheet"}
WHOLE = {"can", "jar", "package", "pkg", "bag", "box", "bottle", "bunch", "head", "carton", "container", "block",
         "stick", "envelope", "packet", "loaf", "tube", "piece", "fillet", "breast", "thigh", "each", "whole",
         "small", "medium", "large", "lime", "lemon"}
CART_URL = {"METRO MARKET": "https://www.metromarket.net/cart", "PICK N SAVE": "https://www.picknsave.com/cart",
            "MARIANOS": "https://www.marianos.com/cart", "KROGER": "https://www.kroger.com/cart"}
MAX_ITEMS = 60
log = logging.getLogger()


def _redirect() -> str:
    return get_settings().site_url.rstrip("/") + REDIRECT_PATH


def _link(actor: dict) -> dict | None:
    return db.data().get(f"PERSON#{actor['pid']}", "KROGER")


def _require_on() -> None:
    if not kroger.configured():
        raise NotFound("Online grocery shopping isn't set up.")


def status(actor: dict) -> dict:
    if not kroger.configured():
        return {"available": False, "linked": False, "store": None}
    link = _link(actor)
    return {"available": True, "linked": bool(link), "store": (link or {}).get("store"),
            "cart_url": cart_url((link or {}).get("store"))}


def cart_url(store: dict | None) -> str:
    return CART_URL.get((store or {}).get("chain", ""), "https://www.kroger.com/cart")


# ── linking ─────────────────────────────────────────────────────────────────

def connect_url(actor: dict) -> str:
    _require_on()
    state = secrets.token_urlsafe(24)
    db.events().put_new({"pk": f"KROGER#{state}", "sk": "STATE", "pid": actor["pid"],
                         "until": int(time.time()) + 900, "ttl": int(time.time()) + 3600})
    return kroger.authorize_url(state, _redirect())


def finish(actor: dict, code, state) -> dict:
    _require_on()
    if not isinstance(code, str) or not isinstance(state, str) or not code or not state or len(code) > 2000 \
            or len(state) > 100:
        raise Invalid("That sign-in link is incomplete — try connecting again.")
    row = db.events().get(f"KROGER#{state}", "STATE")
    db.events().delete(f"KROGER#{state}", "STATE")                    # single use
    if not row or row["until"] < time.time() or row["pid"] != actor["pid"]:
        raise Forbidden("That sign-in link expired or isn't yours — try connecting again.")
    try:
        t = kroger.exchange(code, _redirect())
    except kroger.KrogerError:
        raise Invalid("The store didn't accept that sign-in — try connecting again.") from None
    old = _link(actor) or {}
    db.data().put({"pk": f"PERSON#{actor['pid']}", "sk": "KROGER", "refresh_token": t["refresh_token"],
                   "access_token": t["access_token"], "until": int(time.time()) + int(t.get("expires_in") or 1800),
                   "store": old.get("store"), "at": ids.now()})
    return status(actor)


def unlink(actor: dict) -> dict:
    db.data().delete(f"PERSON#{actor['pid']}", "KROGER")
    return status(actor)


def _require_link(actor: dict) -> dict:
    _require_on()
    link = _link(actor)
    if not link:
        raise Forbidden("Connect your store account first.")
    return link


def _token(actor: dict, link: dict) -> str:
    if link["until"] - 60 > time.time():
        return link["access_token"]
    try:
        t = kroger.refresh(link["refresh_token"])
    except kroger.KrogerError as e:
        if e.status in (400, 401):
            db.data().delete(f"PERSON#{actor['pid']}", "KROGER")
            raise Forbidden("Your store sign-in expired — connect again.") from None
        raise Invalid("Couldn't reach the store — try again in a minute.") from None
    link.update(access_token=t["access_token"], until=int(time.time()) + int(t.get("expires_in") or 1800),
                refresh_token=t.get("refresh_token") or link["refresh_token"])
    db.data().put(link)
    return link["access_token"]


# ── stores ──────────────────────────────────────────────────────────────────

def stores(actor: dict, zip_code) -> list[dict]:
    _require_link(actor)
    if not isinstance(zip_code, str) or not re.fullmatch(r"\d{5}", zip_code.strip()):
        raise Invalid("Enter a 5-digit ZIP code.")
    try:
        found = kroger.stores_near(zip_code.strip())
    except kroger.KrogerError:
        raise Invalid("Couldn't look up stores — try again in a minute.") from None
    return sorted(found, key=lambda s: s["chain"] != "METRO MARKET")   # Metro Market first, then by distance


def set_store(actor: dict, location_id) -> dict:
    link = _require_link(actor)
    if not isinstance(location_id, str) or not re.fullmatch(r"[0-9A-Za-z]{4,20}", location_id):
        raise Invalid("Pick a store.")
    try:
        s = kroger.store(location_id)
    except kroger.KrogerError:
        raise Invalid("Couldn't find that store.") from None
    db.data().put({**link, "store": s})
    return status(actor)


# ── picking products ────────────────────────────────────────────────────────

_SIZE = re.compile(r"(\d+(?:\.\d+)?)\s*(fl\.? ?oz|ounces?|oz|lbs?|g|kg|ml|l|ct|count|pk|pack|gal|qt|pt)\b", re.I)


def _sizes(size: str) -> list[tuple[str, float]]:
    """Every pack measure in a size like "8 ct / 30.4 ounce": ("mass", g) | ("volume", ml) | ("count", n)."""
    out = []
    for m in _SIZE.finditer(size or ""):
        n, u = float(m.group(1)), m.group(2).lower().replace(".", "")
        if u in ("ct", "count", "pk", "pack"):
            out.append(("count", n))
            continue
        unit = units.unit({"lbs": "lb", "gal": "gallon", "qt": "quart", "pt": "pint"}.get(u, u))
        if unit is not None and unit.dim != "other":
            out.append((unit.dim, n * (units.G[unit.key] if unit.dim == "mass" else units.ML[unit.key])))
    return out


def _size(size: str, want: str | None = None) -> tuple[str, float] | None:
    """The measure to compare with the recipe: the one in the same dimension if there is one, else the first."""
    found = _sizes(size)
    return next((x for x in found if x[0] == want), found[0] if found else None)


def packs(qty: float | None, unit: str | None, item: str, size: str) -> int:
    """How many of a product to buy for `qty unit item`. Code, never the model; at least 1, at most 12."""
    if qty is None or qty <= 0:
        return 1
    u = units.unit(unit)
    pack = _size(size, u.dim if u and u.dim in ("mass", "volume") else "count")
    if u is not None and u.dim in ("mass", "volume"):
        if pack and pack[0] == u.dim:
            need = units.to_g(qty, u) if u.dim == "mass" else units.to_ml(qty, u)
        elif pack and pack[0] == "mass":
            need = units.to_g(qty, u, item)                   # by volume in the recipe, by weight on the shelf
        else:
            return 1
        return max(1, min(12, math.ceil(round(need / pack[1], 3)))) if need else 1
    word = _singular(u.key) if u else ""
    if word in PARTS or (u is None and set(_wordset(item)) & PARTS):   # "4 garlic cloves" → one head
        return 1
    if u is None or word in WHOLE:
        if pack and pack[0] == "count":
            return max(1, min(12, math.ceil(qty / pack[1])))
        if pack and pack[0] in ("mass", "volume") and _bulk(item):
            return 1
        return max(1, min(12, math.ceil(qty)))
    return 1


def _singular(word: str) -> str:
    w = word.lower().strip()
    for cut in ("", "es", "s"):
        if cut and w.endswith(cut) and w[: -len(cut)] in PARTS | WHOLE:
            return w[: -len(cut)]
    return {"leaves": "leaf", "loaves": "loaf"}.get(w, w)


def _bulk(item: str) -> bool:
    """Loose produce sold by the bag/pound (carrots, potatoes): one bag covers a recipe's few."""
    text = item.lower()
    return any(w in text for w in ("carrot", "potato", "apple", "onion", "pepper", "lime", "lemon", "banana", "tomato",
                                   "zucchini", "squash", "cucumber"))


FORM = {"wedge", "clove", "sprig", "leaf", "leave", "zest", "slice", "half", "halve", "cube", "chunk", "piece",
        "stalk", "rib", "strip"}


SIZE_WORDS = {"small", "medium", "large", "extra-large", "jumbo", "big", "ripe", "whole"}


def _stem(w: str) -> str:
    """Singular for matching item words to product words: tomatoes/tomato, potatoes/potato, berries/berry."""
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and (w.endswith(("oes", "ches", "shes")) or (w.endswith("es") and w[-3] in "sxz")):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def _wordset(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z]+", text.lower()) if w not in dedupe.STOP and len(w) > 1]


def _core(item: str) -> str:
    """What to shop for: the first of "x or y", without parentheses, sizes or the cut ("medium onion" → "onion",
    "lime wedges" → "lime")."""
    t = re.split(r"\bor\b|/", re.sub(r"\(.*?\)", " ", item), maxsplit=1)[0]
    kept = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]*", t)
            if w.lower() not in SIZE_WORDS and _stem(w) not in FORM]
    return " ".join(kept[:6])


PLAIN = {"onion": "yellow onion", "onions": "yellow onions"}     # what a recipe means by a bare "onion"


def _term(item: str) -> str:
    t = _core(item)
    t = PLAIN.get(t.lower(), t)
    return t if len(t) >= 3 else item[:40]


def _words(p: dict) -> set[str]:
    return set(_wordset(f"{p['brand']} {p['description']}"))


def pick(item: str, candidates: list[dict], remembered: str | None = None) -> int:
    """Index of the product to suggest, or -1 (the person chooses). Remembered pick; else the first available
    product that names every word of the item; else one that names its last word ("plain yogurt" → a yogurt)."""
    ok = [i for i, p in enumerate(candidates) if p["pickup"] and p["in_stock"]]
    if remembered:
        for i in ok:
            if candidates[i]["upc"] == remembered:
                return i
    want = _wordset(_term(item))
    if not want:
        return -1
    return next((i for i in ok if set(want) <= _words(candidates[i])),
                next((i for i in ok if want[-1] in _words(candidates[i])), -1))


PICK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["picks"], "properties": {
    "picks": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                         "required": ["item", "choice", "reason"],
                                         "properties": {"item": {"type": "integer"}, "choice": {"type": "integer"},
                                                        "reason": {"type": "string"}}}}}}


def _money(p: dict) -> str:
    price = p.get("promo") or p.get("price")
    return f" — ${price:.2f}" if isinstance(price, (int, float)) else ""


def ai_choose(pid: str, lines: list[dict]) -> dict[int, int]:
    """lines: [{"line": "2 lb ground beef", "products": [product]}] → {line index: product index, or -1 for none}.
    The model only answers numbers; anything out of range is dropped (the code pick stands)."""
    from recipeagent import llm, usage

    if not lines or not usage.can_spend(pid):
        return {}
    text = []
    for n, x in enumerate(lines, 1):
        text.append(f"{n}. Recipe line: {x['line']}")
        text += [f"   {k}) " + " — ".join(v for v in (p["brand"], p["description"], p["size"]) if v) + _money(p)
                 for k, p in enumerate(x["products"], 1)]
    content = [{"type": "text", "text": "<lines>\n" + "\n".join(text) + "\n</lines>"}]
    try:
        res = llm.structured("shopper", llm.prompt("shop"), content, PICK_SCHEMA, pid=pid)
    except llm.ModelError:
        log.warning(json.dumps({"event": "shop_pick_failed", "lines": len(lines)}))
        return {}
    usage.record(pid, usd=res.cost_usd)
    out: dict[int, int] = {}
    for p in (res.data.get("picks") or []) if isinstance(res.data, dict) else []:
        i, c = p.get("item"), p.get("choice")
        if isinstance(i, int) and isinstance(c, int) and 1 <= i <= len(lines) and 0 <= c <= len(lines[i - 1]["products"]):
            out[i - 1] = c - 1
    return out


def _ask_model(pid: str, lines: list[dict]) -> dict[int, int]:
    """The model runs in the import worker (the only Lambda with Bedrock); locally and in tests, in process."""
    if not lines:
        return {}
    if not os.environ.get("IMPORT_WORKER"):
        return ai_choose(pid, lines)
    try:
        import boto3
        from botocore.config import Config

        r = boto3.client("lambda", config=Config(read_timeout=20, retries={"max_attempts": 0})).invoke(
            FunctionName=os.environ["IMPORT_WORKER"], Payload=json.dumps({"shop_pick": {"pid": pid, "lines": lines}}).encode())
        out = json.loads(r["Payload"].read() or b"{}")
        if r.get("FunctionError"):
            return {}
        return {int(k): int(v) for k, v in (out.get("picks") or {}).items()}
    except Exception:
        log.warning(json.dumps({"event": "shop_pick_unavailable"}))
        return {}


def _memo_key(item_key: str) -> str:
    return "SHOP#" + item_key.split("#")[0][:200]


def match(actor: dict, rid: str, doc: dict, *, scale: float, system: str) -> dict:
    """The grocery list's unchecked items, each with up to 6 products at the chosen store and a suggested pick."""
    link = _require_link(actor)
    recipes.require(actor, rid, "viewer")
    store = link.get("store")
    if not store:
        raise Invalid("Pick a store first.")
    done = grocery.checked(actor, rid)
    rows = [i for g in grocery.build(doc, scale=scale, system=system) for i in g["items"]
            if i["key"] not in done and i["item"].strip().lower() not in SKIP][:MAX_ITEMS]
    hh = actor["household"]
    memo = {r["sk"]: r for r in db.data().query(f"HH#{hh}", "SHOP#")}

    def one(i: dict) -> dict:
        remembered = (memo.get(_memo_key(i["key"])) or {}).get("upc")
        try:
            term = _term(i["item"])
            cands = kroger.search(term, store["id"], limit=8)
            if not cands and len(term.split()) > 1:                 # "smoked paprika" → "paprika"
                cands = kroger.search(term.split()[-1], store["id"], limit=8)
            if remembered and not any(c["upc"] == remembered for c in cands):
                if (p := kroger.product(remembered, store["id"])):
                    cands.insert(0, p)
        except kroger.KrogerError:
            return {**i, "products": [], "pick": -1, "error": "Couldn't search for this one."}
        cands = cands[:7]
        k = pick(i["item"], cands, remembered)
        for c in cands:
            c["quantity"] = packs(i.get("qty"), i.get("unit"), i["item"], c["size"])
        return {**i, "products": cands, "pick": k, "remembered": bool(remembered and k >= 0
                                                                       and cands[k]["upc"] == remembered),
                "have": i["item"].strip().lower() in HAVE}

    with ThreadPoolExecutor(max_workers=6) as pool:
        items = list(pool.map(one, rows))
    # the model picks for everything the household hasn't chosen before, among products it could actually add
    ask = [(n, [k for k, c in enumerate(i["products"]) if c["pickup"] and c["in_stock"]])
           for n, i in enumerate(items) if i["products"] and not i.get("remembered")]
    ask = [(n, ok) for n, ok in ask if ok]
    lines = [{"line": " ".join(x for x in (items[n]["amount"], items[n]["item"]) if x)
              + (f", {items[n]['note']}" if items[n].get("note") else ""),
              "products": [{k: items[n]["products"][j][k] for k in ("brand", "description", "size", "price", "promo")}
                           for j in ok]} for n, ok in ask]
    for line_no, choice in _ask_model(actor["pid"], lines).items():
        n, ok = ask[line_no]
        items[n]["pick"] = ok[choice] if choice >= 0 else -1
        items[n]["by"] = "ai"
    return {"store": store, "items": items, "cart_url": cart_url(store)}


# ── adding to the cart ──────────────────────────────────────────────────────

def add(actor: dict, items) -> dict:
    """items: [{key, upc, quantity, description?, size?}] — what the person kept on the review screen."""
    link = _require_link(actor)
    if not isinstance(items, list) or not items or len(items) > MAX_ITEMS:
        raise Invalid("Pick at least one product.")
    clean = []
    for it in items:
        if not isinstance(it, dict) or not re.fullmatch(r"\d{8,14}", str(it.get("upc") or "")) \
                or not isinstance(it.get("quantity"), int) or not 1 <= it["quantity"] <= 24:
            raise Invalid("One of those products isn't right — reload and try again.")
        clean.append(it)
    token = _token(actor, link)
    try:
        kroger.cart_add(token, [{"upc": it["upc"], "quantity": it["quantity"]} for it in clean])
    except kroger.KrogerError as e:
        if e.status == 401:
            db.data().delete(f"PERSON#{actor['pid']}", "KROGER")
            raise Forbidden("Your store sign-in expired — connect again.") from None
        raise Invalid("The store didn't take those items — try again in a minute.") from None
    from recipeagent import usage

    usage.record(actor["pid"], carts=1)
    for it in clean:                                               # remember the household's choices
        if isinstance(it.get("key"), str) and it["key"]:
            db.data().put({"pk": f"HH#{actor['household']}", "sk": _memo_key(it["key"]), "upc": str(it["upc"]),
                           "description": str(it.get("description") or "")[:200],
                           "size": str(it.get("size") or "")[:40], "at": ids.now()})
    return {"added": len(clean), "units": sum(it["quantity"] for it in clean),
            "cart_url": cart_url(link.get("store"))}
