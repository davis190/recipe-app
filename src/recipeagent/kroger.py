"""Kroger client — Metro Market and Kroger's other stores (Pick 'n Save, Mariano's, Kroger, …) share one API.

The app's client id + secret are an SSM SecureString (`kroger-oauth` = {"client_id", "client_secret"}). Store and
product search use an app token (client credentials); adding to a cart uses the shopper's own token from Kroger's
sign-in page (authorization code), so items land in *their* cart. The public API can add to a cart but not read it.

Tests set `FAKE` to a function (method, path, *, form, body, auth) → (status, json); nothing here talks to Kroger.
"""

from __future__ import annotations

import base64
import functools
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from recipeagent import secrets

API = "https://api.kroger.com/v1"
SCOPES = "product.compact cart.basic:write profile.compact"
FAKE: Callable[..., tuple[int, dict]] | None = None


class KrogerError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(message or f"Kroger said {status}")
        self.status = status


@functools.cache
def _creds() -> dict:
    return json.loads(secrets.get_secret("kroger-oauth"))


def configured() -> bool:
    if FAKE is not None:
        return True
    try:
        c = _creds()
    except Exception:
        return False
    return bool(c.get("client_id") and c.get("client_secret"))


def _basic() -> str:
    c = _creds() if FAKE is None else {"client_id": "test", "client_secret": "test"}
    return "Basic " + base64.b64encode(f"{c['client_id']}:{c['client_secret']}".encode()).decode()


def _http(method: str, path: str, *, form: dict | None = None, body: dict | None = None,
          auth: str = "") -> dict:
    if FAKE is not None:
        status, out = FAKE(method, path, form=form, body=body, auth=auth)
    else:
        data, ctype = None, None
        if form is not None:
            data, ctype = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
        elif body is not None:
            data, ctype = json.dumps(body).encode(), "application/json"
        headers = {"Authorization": auth, "Accept": "application/json"}
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(API + path, data=data, method=method, headers=headers)  # noqa: S310 — fixed host
        try:
            with urllib.request.urlopen(req, timeout=12) as r:  # noqa: S310
                raw = r.read()
                status, out = r.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            status, out = e.code, {}
        except (urllib.error.URLError, TimeoutError):
            raise KrogerError(503, "Couldn't reach Kroger.") from None
    if status >= 400:
        raise KrogerError(status)
    return out


# ── shopper sign-in (authorization code) ────────────────────────────────────

def authorize_url(state: str, redirect_uri: str) -> str:
    cid = _creds()["client_id"] if FAKE is None else "test"
    q = {"scope": SCOPES, "response_type": "code", "client_id": cid, "redirect_uri": redirect_uri, "state": state}
    return f"{API}/connect/oauth2/authorize?{urllib.parse.urlencode(q)}"


def exchange(code: str, redirect_uri: str) -> dict:
    """{access_token, refresh_token, expires_in} for the shopper who just signed in."""
    return _http("POST", "/connect/oauth2/token", auth=_basic(),
                 form={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})


def refresh(refresh_token: str) -> dict:
    return _http("POST", "/connect/oauth2/token", auth=_basic(),
                 form={"grant_type": "refresh_token", "refresh_token": refresh_token})


def cart_add(access_token: str, items: list[dict]) -> None:
    """items: [{upc, quantity}] → the shopper's cart, for pickup."""
    _http("PUT", "/cart/add", auth=f"Bearer {access_token}",
          body={"items": [{"upc": i["upc"], "quantity": i["quantity"], "modality": "PICKUP"} for i in items]})


# ── stores and products (app token) ─────────────────────────────────────────

_app = {"token": "", "until": 0.0}
_app_lock = threading.Lock()


def _app_token() -> str:
    with _app_lock:
        if _app["until"] - 60 < time.time():
            t = _http("POST", "/connect/oauth2/token", auth=_basic(),
                      form={"grant_type": "client_credentials", "scope": "product.compact"})
            _app.update(token=t["access_token"], until=time.time() + float(t.get("expires_in") or 1800))
        return _app["token"]


def _get(path: str, params: dict) -> dict:
    return _http("GET", f"{path}?{urllib.parse.urlencode(params)}", auth=f"Bearer {_app_token()}")


def _store(loc: dict) -> dict:
    a = loc.get("address") or {}
    return {"id": loc["locationId"], "chain": loc.get("chain") or "", "name": loc.get("name") or "",
            "address": ", ".join(x for x in (a.get("addressLine1"), a.get("city"), a.get("state")) if x)}


def stores_near(zip_code: str, limit: int = 10) -> list[dict]:
    return [_store(x) for x in _get("/locations", {"filter.zipCode.near": zip_code, "filter.limit": limit})
            .get("data", [])]


def store(location_id: str) -> dict:
    return _store(_get(f"/locations/{location_id}", {}).get("data") or {})


def _product(d: dict) -> dict | None:
    item = (d.get("items") or [None])[0]
    if not item or not d.get("upc"):
        return None
    price = item.get("price") or {}
    imgs = d.get("images") or []
    front = next((i for i in imgs if i.get("featured")), imgs[0] if imgs else {})
    sizes = {s.get("size"): s.get("url") for s in front.get("sizes", [])}
    image = sizes.get("thumbnail") or sizes.get("small") or ""
    stock = (item.get("inventory") or {}).get("stockLevel") or ""
    return {"upc": d["upc"], "brand": d.get("brand") or "", "description": d.get("description") or "",
            "size": item.get("size") or "", "sold_by": item.get("soldBy") or "",
            "price": price.get("regular"), "promo": price.get("promo") or None, "image": image,
            "pickup": bool((item.get("fulfillment") or {}).get("curbside")),
            "in_stock": stock != "TEMPORARILY_OUT_OF_STOCK"}


def search(term: str, location_id: str, limit: int = 8) -> list[dict]:
    rows = _get("/products", {"filter.term": term, "filter.locationId": location_id, "filter.limit": limit})
    return [p for d in rows.get("data", []) if (p := _product(d))]


def product(upc: str, location_id: str) -> dict | None:
    try:
        return _product(_get(f"/products/{upc}", {"filter.locationId": location_id}).get("data") or {})
    except KrogerError as e:
        if e.status == 404:
            return None
        raise
