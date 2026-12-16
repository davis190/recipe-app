"""Integrations Lambda: healthagent's calls (SPEC §9). Cross-account lambda:InvokeFunction only — no HTTP route;
the resource policy allows exactly one role in the health account (`healthagent-recipecaller`).

  recipes.search {email, query, limit?}   recipes the person can see (every cookbook they're in): ids, titles,
                                          links, time, servings, tags, and per-serving nutrition if already
                                          estimated. Never ratings, feedback, preferences or other people.

healthagent asserts the person by their verified email; an email that isn't a recipe-app login gets "not_linked".
Every request and response is checked against the shared contract (config/health_contract.json).
Logs carry op, status and duration only.
"""

from __future__ import annotations

import json
import logging
import time

from recipeagent import contract, db
from recipeagent.domain import nutrition, people, search
from recipeagent.settings import get_settings

log = logging.getLogger()
log.setLevel(logging.INFO)


def recipes_search(req: dict) -> dict:
    p = people.by_email(req["email"])
    if not p:
        return {"ok": False, "error": "not_linked"}
    hits = search.search(p, {"q": req.get("query") or ""})[: req.get("limit") or 8]
    site = get_settings().site_url
    out = []
    for h in hits:
        m = db.data().get(f"RECIPE#{h['rid']}", "META") or {}
        v = db.data().get(f"RECIPE#{h['rid']}", f"V#{m.get('main', 1):04d}") or {}
        servings = ((v.get("doc") or {}).get("servings") or {}).get("value")
        tags = sorted({t["name"] for c in h["cookbooks"] for t in c["tags"]})
        out.append({"rid": h["rid"], "title": h["title"][:200], "url": f"{site}/recipes/{h['rid']}",
                    "total_min": h.get("total_min"), "servings": servings, "tags": tags[:12],
                    "per_serving": nutrition.cached_main(h["rid"], m["main"]) if m.get("main") else None})
    return {"ok": True, "results": out}


OPS = {"recipes.search": recipes_search}


def handler(event, _context):
    t0 = time.monotonic()
    op = event.get("op") if isinstance(event, dict) else None
    status = "ok"
    try:
        if op not in OPS:
            raise contract.ContractError("unknown op")
        contract.validate(op, "request", event)
        out = OPS[op](event)
        if out.get("ok"):
            try:
                contract.validate(op, "response", out)
            except contract.ContractError:
                log.exception("integration response broke the contract")
                out = {"ok": False, "error": "internal"}
        status = out.get("error") or "ok"
    except contract.ContractError as e:
        status, out = "bad_request", {"ok": False, "error": "bad_request", "message": str(e)[:300]}
    except Exception:
        log.exception("integration failed")
        status, out = "unavailable", {"ok": False, "error": "unavailable"}
    log.info(json.dumps({"event": "integration", "op": op if op in OPS else "unknown", "status": status,
                         "ms": int((time.monotonic() - t0) * 1000)}))
    return out
