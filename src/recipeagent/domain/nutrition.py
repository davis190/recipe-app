"""Nutrition from healthagent, and "Log as meal" (SPEC §9).

- Only people registered in both apps see any of it: healthagent says whether a verified email is linked (the
  person opted in there with `/health integrations enable recipes`). The answer is cached on the person.
- The recipe app never does nutrition math and never stores health data: it sends the version's ingredients
  (qty, unit, item, stated metric weight) and servings, and stores exactly the per-serving numbers healthagent
  returns, once per recipe version. A version whose ingredients or servings were corrected is estimated again.
  Missing nutrients stay missing ("unknown"), and partial totals are shown as partial.
- "Log as meal" / "Save as usual meal" only *propose*: healthagent posts a pending item the person confirms there.

Items (data table):
  PERSON#<pid>   HEALTH            linked, at       (cache of link.status: 6 h if linked, 10 min if not)
  RECIPE#<rid>   NUTRITION#<n>     status estimating | ready | error | no_servings, key, ref, per_serving,
                                   coverage, ingredients, servings, at
Estimates run in the import worker ({"nutrition": {rid, n, pid}}); they count toward the daily limit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time

from recipeagent import db, health
from recipeagent.domain import people, recipes, units
from recipeagent.domain.errors import Busy, Forbidden, Invalid

log = logging.getLogger(__name__)
LINK_CACHE_S = 6 * 3600             # "linked" is re-checked every 6 h …
UNLINKED_CACHE_S = 10 * 60          # … "not linked" every 10 min, so opting in shows up soon
ESTIMATE_STALE_S = 15 * 60          # an "estimating" row older than this is retried
ESTIMATES_PER_DAY = 60
LABELS = {"energy_kcal": "Calories", "protein_g": "Protein", "carbohydrate_g": "Carbs", "fat_g": "Fat",
          "saturated_fat_g": "Saturated fat", "fiber_g": "Fiber", "sugars_g": "Sugars",
          "added_sugars_g": "Added sugars", "sodium_mg": "Sodium", "cholesterol_mg": "Cholesterol"}


# ── who sees it ──────────────────────────────────────────────────────────────

def linked(person: dict, *, refresh: bool = False) -> bool:
    if not health.configured() or not person.get("email"):
        return False
    row = db.data().get(f"PERSON#{person['pid']}", "HEALTH")
    if row and not refresh and time.time() - row["at"] < (LINK_CACHE_S if row["linked"] else UNLINKED_CACHE_S):
        return bool(row["linked"])
    try:
        on = health.call("link.status", person["email"])["linked"]
    except health.HealthError:
        log.warning(json.dumps({"event": "health_link_check_failed"}))
        if row and row["linked"]:                        # healthagent unreachable: keep a "linked" answer …
            return True
        on = False                                       # … else "not linked" for a few minutes, not every request
    db.data().put({"pk": f"PERSON#{person['pid']}", "sk": "HEALTH", "linked": on, "at": int(time.time())})
    return on


# ── what is sent ─────────────────────────────────────────────────────────────

def payload(doc: dict) -> dict | None:
    """The contract's recipe object, or None when the recipe doesn't say how many servings it makes."""
    servings = (doc.get("servings") or {}).get("value")
    if not servings or servings <= 0:
        return None
    ings = []
    for i in doc["ingredients"]:
        row = {"id": i["id"], "item": (i.get("item") or i.get("text") or "?")[:200], "text": (i.get("text") or "")[:400],
               "qty": i.get("qty"), "qty_max": i.get("qty_max"), "unit": (i.get("unit") or None)}
        m, u = i.get("metric") or {}, units.unit(i.get("unit"))
        if m.get("prov") == "stated" and m.get("unit") in ("g", "kg"):        # the source gave the weight
            row["grams"] = m["qty"] * (1000 if m["unit"] == "kg" else 1)
        elif u and u.key in ("g", "kg") and i.get("qty") is not None:
            row["grams"] = i["qty"] * (1000 if u.key == "kg" else 1)
        ings.append(row)
    if not ings:
        return None
    return {"title": doc["title"][:200], "servings": float(min(servings, 200)), "ingredients": ings[:80]}


def _key(p: dict | None) -> str:
    return hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:24] if p else "none"


# ── per version ──────────────────────────────────────────────────────────────

def _row(rid: str, n: int) -> dict | None:
    return db.data().get(f"RECIPE#{rid}", f"NUTRITION#{n:04d}")


def view_row(row: dict | None) -> dict | None:
    if not row:
        return None
    out = {"status": row["status"], "servings": row.get("servings")}
    if row["status"] == "ready":
        out |= {"per_serving": row["per_serving"], "coverage": row["coverage"], "labels": LABELS,
                "not_counted": row.get("not_counted") or []}
    if row["status"] == "error":
        out["error"] = row.get("error") or "healthagent couldn't estimate this right now."
    return out


def for_view(actor: dict, rid: str, n: int, doc: dict) -> dict | None:
    """What the recipe page shows (None: the person isn't linked). Starts an estimate when there's none yet."""
    if not linked(actor):
        return None
    p = payload(doc)
    if not p:
        return {"status": "no_servings"}
    row = _row(rid, n)
    stale = row and (row.get("key") != _key(p) or
                     (row["status"] == "estimating" and time.time() - row["at"] > ESTIMATE_STALE_S))
    if not row or stale:
        try:
            start(actor, rid, n, doc)
        except Busy as e:
            return {"status": "error", "error": str(e)}
        row = _row(rid, n)
    return view_row(row)


def start(actor: dict, rid: str, n: int, doc: dict, *, force: bool = False) -> dict:
    from recipeagent import usage

    p = payload(doc)
    if not p:
        raise Invalid("Add how many servings this makes first — nutrition is per serving.")
    row = _row(rid, n)
    if row and row["status"] == "estimating" and time.time() - row["at"] < ESTIMATE_STALE_S:
        return view_row(row)
    if row and row["status"] == "ready" and row.get("key") == _key(p) and not force:
        return view_row(row)
    if usage.nutrition_today(actor["pid"]) >= ESTIMATES_PER_DAY:
        raise Busy("You've reached today's nutrition estimates — it resets at midnight UTC.")
    row = {"pk": f"RECIPE#{rid}", "sk": f"NUTRITION#{n:04d}", "status": "estimating", "key": _key(p),
           "by": actor["pid"], "at": int(time.time())}
    db.data().put(row)
    usage.record(actor["pid"], nutrition=1)
    _dispatch(rid, n, actor["pid"])
    return view_row(_row(rid, n))


def _dispatch(rid: str, n: int, pid: str) -> None:
    from recipeagent.settings import get_settings

    if not get_settings().is_aws:
        run(rid, n, pid)
        return
    import boto3

    boto3.client("lambda").invoke(FunctionName=os.environ["IMPORT_WORKER"], InvocationType="Event",
                                  Payload=json.dumps({"nutrition": {"rid": rid, "n": n, "pid": pid}}).encode())


def run(rid: str, n: int, pid: str) -> dict:
    """Import worker: ask healthagent and store its numbers. Only acts on a row still "estimating"."""
    row = _row(rid, n)
    if not row or row["status"] != "estimating":
        return {"skipped": True}
    person = people.get(pid)
    doc = recipes.version(rid, n)["doc"]
    p = payload(doc)
    new = {**row, "at": int(time.time())}
    try:
        if not person or not person.get("email") or not p:
            raise health.HealthError("bad_request", "nothing to estimate")
        out = health.call("nutrition.estimate", person["email"], recipe=p)
        names = {i["id"]: i["item"] for i in p["ingredients"]}
        why = {"no_amount": "no amount", "no_match": "no match", "no_weight": "no weight"}
        new |= {"status": "ready", "key": _key(p), "ref": out["estimate_ref"], "servings": out["servings"],
                "per_serving": out["per_serving"], "coverage": out["coverage"],
                "not_counted": [{"item": names.get(i["id"], i["id"]), "why": why[i["status"]]}
                                for i in out["ingredients"] if i["status"] != "counted"]}
    except health.HealthError as e:
        new |= {"status": "error", "error": {"not_linked": "healthagent doesn't have you linked anymore.",
                                             "bad_request": "This recipe couldn't be estimated."}.get(
                    e.code, "healthagent couldn't estimate this right now — try again later.")}
        log.warning(json.dumps({"event": "nutrition_failed", "rid": rid, "code": e.code}))
    db.data().put(new)
    return {"status": new["status"]}


# ── log / save (proposals confirmed in healthagent) ──────────────────────────

def _ready(actor: dict, rid: str, n: int | None) -> tuple[dict, dict, int]:
    m, _ = recipes.require(actor, rid, "viewer")
    if not linked(actor):
        raise Forbidden("Link healthagent first: in Slack, /health integrations enable recipes.")
    n = int(n or m["main"])
    row = _row(rid, n)
    if not row or row["status"] != "ready" or not row.get("ref"):
        raise Busy("Nutrition for this version isn't ready yet.")
    return m, row, n


def _url(rid: str, n: int, m: dict) -> str:
    from recipeagent.settings import get_settings

    return f"{get_settings().site_url}/recipes/{rid}" + ("" if n == m["main"] else f"?v={n}")


def _propose(actor: dict, rid: str, n: int | None, op: str, request_id: str | None, **fields) -> dict:
    m, row, n = _ready(actor, rid, n)
    try:
        out = health.call(op, actor["email"], request_id, estimate_ref=row["ref"], title=m["title"][:200],
                          url=_url(rid, n, m), **fields)
    except health.HealthError as e:
        if e.code == "estimate_expired":
            start(actor, rid, n, recipes.version(rid, n)["doc"], force=True)
            raise Busy("healthagent needed a fresh estimate — try again in a minute.") from None
        if e.code == "not_linked":
            db.data().delete(f"PERSON#{actor['pid']}", "HEALTH")
            raise Forbidden("healthagent doesn't have you linked anymore.") from None
        raise Busy("healthagent didn't answer — try again in a minute.") from None
    return {"where": out["where"], "replayed": bool(out.get("replayed"))}


def log_meal(actor: dict, rid: str, n: int | None, servings_eaten, request_id: str | None = None) -> dict:
    try:
        s = float(servings_eaten)
    except (TypeError, ValueError):
        raise Invalid("How many servings did you eat?") from None
    if not 0 < s <= 20:
        raise Invalid("Servings eaten must be between 0 and 20.")
    return _propose(actor, rid, n, "meal.propose", request_id, servings_eaten=s)


def save_meal(actor: dict, rid: str, n: int | None, request_id: str | None = None) -> dict:
    return _propose(actor, rid, n, "saved_meal.propose", request_id)


def cached_main(rid: str, main: int) -> dict | None:
    """Per-serving numbers already estimated for the main version (recipes.search for healthagent)."""
    row = _row(rid, main)
    return row["per_serving"] if row and row["status"] == "ready" else None
