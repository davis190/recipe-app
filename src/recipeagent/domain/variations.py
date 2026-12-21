"""Feedback → variations → versions (SPEC §7).

- **Feedback** is free text tied to a version. Anyone who can see the recipe can leave it; it's kept whether or
  not a variation comes of it. Feedback from anyone but the owner lands in the owner's inbox (web badge) and, if
  the owner uses Slack, a DM with a *Draft variation* button.
- **Only the owner** drafts, accepts or discards variations and pins the main version.
- A draft is a **structured diff** from the model (change / add / remove an ingredient or step, each with a
  reason). Code applies it — ids, step wiring, metric amounts and the table layout are never the model's — and
  writes the human-readable labels ("cinnamon: 1 tsp → 1/2 tsp") from the before/after values.
- **Accept** applies the kept changes (unticking one is the "edit") to the base version and saves vN+1, which
  becomes **main**. Older versions stay and keep their own ratings. **Pin** makes an older version main again;
  nothing ever moves main back on its own.
- After feedback the model may propose a house preference; it's saved only when the person who gave the
  feedback says yes (preferences.py).

Items (data table):
  RECIPE#<rid>  FB#<fbid>        n, text, by, at, status (open | drafting | proposed | accepted | discarded | noted),
                                 prop?, pref? {statement, items}, pref_status? (asked | saved | declined), prefid?
  RECIPE#<rid>  PROP#<propid>    base, fbid?, prefid?, status (drafting | ready | nothing | failed | accepted |
                                 discarded), summary, ops [...], preview [{label, reason}], by, at, n? (accepted as)
  PERSON#<pid>  INBOX#<at>#<fbid>  rid, fbid, by, seen        (feedback on your recipes from other people)
  RECIPE#<rid>  V#<nnnn>         … kind "variation", based_on, summary, changes, fbid?, propid, prefs_addressed
"""

from __future__ import annotations

import copy
import json
import logging
import os
from datetime import UTC, datetime

from recipeagent import db
from recipeagent.domain import ids, people, preferences, recipes, render, schema, table, units
from recipeagent.domain.errors import Conflict, Forbidden, Invalid, NotFound

log = logging.getLogger()
MAX_FEEDBACK = 1000
STALE_DRAFT_S = 16 * 60
OWNER_ONLY = "Only the person who added this recipe can make variations of it."

# ── the model's diff ────────────────────────────────────────────────────────
OPS = ["change_ingredient", "add_ingredient", "remove_ingredient", "change_step", "add_step", "remove_step"]
_S, _N = {"type": "string"}, {"type": "number"}
_OP = {"type": "object", "additionalProperties": False, "properties": {
    "op": {"type": "string", "enum": OPS},
    "target": _S,                    # ingredient or step id (change_* / remove_*); "" for add_*
    "step": _S,                      # add_ingredient: the step that uses it; add_step: the step it feeds into
    "inputs": {"type": "array", "items": _S},     # add_step: ingredient / step ids it combines
    "qty": _N, "qty_max": _N, "unit": _S, "item": _S, "note": _S,
    "amount": {"type": "string", "enum": ["stated", "to_taste", "not_given"]},
    "aisle": {"type": "string", "enum": schema.AISLES},
    "action": _S, "detail": _S, "time_min": _N, "temp_f": _N,
    "reason": _S}}
_OP["required"] = list(_OP["properties"])
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["summary", "changes", "preference"],
          "properties": {
              "summary": _S,
              "changes": {"type": "array", "items": _OP},
              "preference": {"type": "object", "additionalProperties": False, "required": ["statement", "items"],
                             "properties": {"statement": _S, "items": {"type": "array", "items": _S}}}}}


class _Skip(Exception):
    pass


def _need(x, why: str):
    if not x:
        raise _Skip(why)
    return x


def _amount(i: dict) -> str:
    if i.get("qty") is None:
        return "to taste" if i.get("amount") == "to_taste" else ""
    return render._original(i["qty"], i.get("qty_max"), i.get("unit"))


def _line(i: dict) -> str:
    return " ".join(x for x in (_amount(i), i["item"]) if x) + (f", {i['note']}" if i.get("note") else "")


def _step_name(s: dict) -> str:
    return s.get("action") or (s.get("detail") or "")[:40] or s["id"]


def _new_id(prefix: str, taken: set[str]) -> str:
    k = 1
    while f"{prefix}{k}" in taken:
        k += 1
    taken.add(f"{prefix}{k}")
    return f"{prefix}{k}"


def _text(v, n: int = 200) -> str | None:
    v = " ".join(str(v or "").split())
    return v[:n] or None


def _pos(v) -> float | None:
    try:
        x = float(v or 0)
    except (TypeError, ValueError):
        return None
    return x if 0 < x < 100_000 else None


def _apply_one(doc: dict, op: dict, taken: set[str]) -> str:
    ings = {i["id"]: i for i in doc["ingredients"]}
    steps = {s["id"]: s for s in doc["steps"]}
    kind, target = op.get("op"), str(op.get("target") or "")

    if kind == "change_ingredient":
        i = _need(ings.get(target), "unknown ingredient")
        before = _line(i)
        if (q := _pos(op.get("qty"))) is not None:
            i["qty"], i["amount"] = q, "stated"
            i["qty_max"] = _pos(op.get("qty_max")) if (_pos(op.get("qty_max")) or 0) > q else None
        elif op.get("amount") == "to_taste":
            i["qty"] = i["qty_max"] = None
            i["amount"] = "to_taste"
        if u := _text(op.get("unit"), 30):
            i["unit"] = u
        if it := _text(op.get("item")):
            i["item"] = it
        if nt := _text(op.get("note")):
            i["note"] = nt
        after = _line(i)
        if after == before:
            raise _Skip("no change")
        i["text"], i["prov"] = after, "variation"
        i["metric"] = schema._metric({}, i, "")
        return f"{before} → {_amount(i) or 'to taste'}" if i["item"] in before else f"{before} → {after}"

    if kind == "add_ingredient":
        item = _need(_text(op.get("item")), "no item")
        q = _pos(op.get("qty"))
        i = {"id": _new_id("v", taken), "item": item, "note": _text(op.get("note")), "group": None,
             "aisle": op.get("aisle") if op.get("aisle") in schema.AISLES else "other",
             "amount": "stated" if q else ("to_taste" if op.get("amount") == "to_taste" else "not_given"),
             "qty": q, "qty_max": None, "unit": _text(op.get("unit"), 30) if q else None, "prov": "variation"}
        i["text"] = _line(i)
        i["metric"] = schema._metric({}, i, "")
        user = steps.get(str(op.get("step") or ""))
        if user and user["kind"] != "prep":
            doc["ingredients"].insert(_ing_index(doc, user), i)
            user["inputs"].append(i["id"])
        else:
            doc["ingredients"].append(i)
        return f"Add {_line(i)}"

    if kind == "remove_ingredient":
        i = _need(ings.get(target), "unknown ingredient")
        doc["ingredients"].remove(i)
        for s in doc["steps"]:
            s["inputs"] = [x for x in s["inputs"] if x != target]
        return f"Remove {_line(i)}"

    if kind == "change_step":
        s = _need(steps.get(target), "unknown step")
        before = (s["action"], s["detail"], json.dumps(s.get("time")), json.dumps(s.get("temp")))
        if a := _text(op.get("action"), 60):
            s["action"] = a
        if d := _text(op.get("detail"), 1000):
            s["detail"] = d
        if (tm := _pos(op.get("time_min"))) is not None:
            s["time"] = {"min": round(tm), "max": None}
        if (tf := _pos(op.get("temp_f"))) is not None and 150 <= tf <= 600:
            s["temp"] = {"f": round(tf), "c": units.f_to_c(tf), "prov": "derived"}
        if before == (s["action"], s["detail"], json.dumps(s.get("time")), json.dumps(s.get("temp"))):
            raise _Skip("no change")
        return f"Change step “{_step_name(s)}”"

    if kind == "add_step":
        action, detail = _text(op.get("action"), 60), _text(op.get("detail"), 1000)
        if not (action or detail):
            raise _Skip("empty step")
        prep_ids = {x["id"] for x in doc["steps"] if x["kind"] == "prep"}
        inputs = [x for x in dict.fromkeys(str(v) for v in op.get("inputs") or [])
                  if (x in ings or x in steps) and x not in prep_ids]
        feeds = steps.get(str(op.get("step") or ""))
        if feeds and (feeds["kind"] == "prep" or feeds["id"] in inputs):
            feeds = None
        s = {"id": _new_id("vs", taken), "kind": "step" if inputs else "prep", "action": action or "",
             "detail": detail or action or "", "inputs": inputs}
        if (tm := _pos(op.get("time_min"))) is not None:
            s["time"] = {"min": round(tm), "max": None}
        if (tf := _pos(op.get("temp_f"))) is not None and 150 <= tf <= 600:
            s["temp"] = {"f": round(tf), "c": units.f_to_c(tf), "prov": "derived"}
        slot = None
        for other in doc["steps"]:                    # each input is used by exactly one step: take them over
            hit = [n for n, x in enumerate(other["inputs"]) if x in inputs]
            if hit and other is feeds:
                slot = hit[0]
            other["inputs"] = [x for x in other["inputs"] if x not in inputs]
        if feeds:
            feeds["inputs"].insert(slot if slot is not None else len(feeds["inputs"]), s["id"])
            doc["steps"].insert(doc["steps"].index(feeds), s)
        elif s["kind"] == "prep":
            doc["steps"].insert(sum(1 for x in doc["steps"] if x["kind"] == "prep"), s)
        else:
            doc["steps"].append(s)
        return f"New step: {_step_name(s)}"

    if kind == "remove_step":
        s = _need(steps.get(target), "unknown step")
        doc["steps"].remove(s)
        for other in doc["steps"]:                    # whoever used its result now takes its inputs directly
            if target in other["inputs"]:
                k = other["inputs"].index(target)
                other["inputs"][k:k + 1] = s["inputs"]
        return f"Remove step “{_step_name(s)}”"

    raise _Skip("unknown change")


def _ing_index(doc: dict, step: dict) -> int:
    """Put a new ingredient right after the last ingredient its step already uses (keeps the list readable)."""
    pos = [n for n, i in enumerate(doc["ingredients"]) if i["id"] in step["inputs"]]
    return (max(pos) + 1) if pos else len(doc["ingredients"])


def apply(base: dict, ops: list[dict], skip: set[int] | None = None) -> tuple[dict, list[dict], list[dict]]:
    """Apply the kept ops to a copy of `base` → (new doc, applied [{i, label, reason}], dropped [{i, why}])."""
    doc = copy.deepcopy(base)
    had_inputs = {s["id"] for s in doc["steps"] if s.get("inputs")}
    taken = {i["id"] for i in doc["ingredients"]} | {s["id"] for s in doc["steps"]}
    applied, dropped = [], []
    for n, op in enumerate(ops):
        if skip and n in skip:
            continue
        try:
            label = _apply_one(doc, op, taken)
        except _Skip as e:
            dropped.append({"i": n, "why": str(e)})
            continue
        applied.append({"i": n, "label": label, "reason": _text(op.get("reason"), 300) or ""})
    gone = True
    while gone:                                       # a step left combining nothing (its only ingredient went)
        gone = False
        for s in list(doc["steps"]):
            if s["id"] in had_inputs and not s["inputs"]:
                doc["steps"].remove(s)
                for other in doc["steps"]:
                    other["inputs"] = [x for x in other["inputs"] if x != s["id"]]
                gone = True
    ing_ids = {i["id"] for i in doc["ingredients"]}
    doc["review"] = [r for r in doc.get("review") or []
                     if not r["field"].startswith("ingredients.") or r["field"].split(".")[1] in ing_ids]
    doc["instructions"] = []                          # the source's method text no longer matches; steps do
    doc["table_issues"] = table.layout(doc)["issues"]
    return doc, applied, dropped


# ── feedback ────────────────────────────────────────────────────────────────

def _fb(rid: str, fbid: str) -> dict:
    f = db.data().get(f"RECIPE#{rid}", f"FB#{fbid}")
    if not f:
        raise NotFound("Feedback not found.")
    return f


def leave_feedback(actor: dict, rid: str, text, *, n: int | None = None, draft: bool = True,
                   notify: dict | None = None) -> dict:
    """Store feedback. The owner's own feedback starts a draft (unless draft=False); anyone else's notifies the
    owner. Returns {"feedback", "proposal"?}."""
    m, _ = recipes.require(actor, rid, "viewer")
    text = " ".join(str(text or "").split())
    if not text:
        raise Invalid("Say what you'd change.")
    if len(text) > MAX_FEEDBACK:
        raise Invalid(f"Feedback is limited to {MAX_FEEDBACK} characters.")
    n = int(n or m["main"])
    recipes.version(rid, n)
    fbid = ids.new_id("fb")
    f = {"pk": f"RECIPE#{rid}", "sk": f"FB#{fbid}", "fbid": fbid, "rid": rid, "n": n, "text": text,
         "by": actor["pid"], "at": ids.now(), "status": "open"}
    db.data().put(f)
    out = {"feedback": f}
    if m["owner"] == actor["pid"]:
        if draft:
            from recipeagent import usage

            try:
                out["proposal"] = start_draft(actor, rid, fbid=fbid, notify=notify)
            except usage.LimitReached as e:
                out["draft_error"] = str(e)
    else:
        db.data().put({"pk": f"PERSON#{m['owner']}", "sk": f"INBOX#{f['at']}#{fbid}", "rid": rid, "fbid": fbid,
                       "by": actor["pid"], "seen": False})
        try:
            from recipeagent.slack import notify as slack_notify

            slack_notify.feedback_left(m, f, actor)
        except Exception:
            log.warning(json.dumps({"event": "feedback_dm_failed", "rid": rid}))
    return out


def feedback_for(actor: dict, rid: str) -> list[dict]:
    """Owner: all feedback. Others: their own. Newest first."""
    m, _ = recipes.require(actor, rid, "viewer")
    rows = db.data().query(f"RECIPE#{rid}", "FB#")
    if m["owner"] != actor["pid"]:
        rows = [f for f in rows if f["by"] == actor["pid"]]
    names: dict[str, str] = {}
    out = []
    for f in sorted(rows, key=lambda x: x["at"], reverse=True)[:50]:
        if f["by"] not in names:
            p = people.get(f["by"])
            names[f["by"]] = p["name"] if p else "Someone"
        row = {k: f.get(k) for k in ("fbid", "n", "text", "at", "status", "prop")}
        row |= {"by": names[f["by"]], "you": f["by"] == actor["pid"]}
        if f["by"] == actor["pid"] and f.get("pref") and f.get("pref_status") == "asked":
            row["pref"] = f["pref"]
        out.append(row)
    return out


def answer_preference(actor: dict, rid: str, fbid: str, scope) -> dict | None:
    """The feedback's author answers "save this as a house preference?": household | me | <pid> | no."""
    f = _fb(rid, fbid)
    if f["by"] != actor["pid"]:
        raise Forbidden("Only the person who gave this feedback can answer that.")
    if not f.get("pref") or f.get("pref_status") != "asked":
        raise Invalid("There's no preference waiting on this feedback.")
    if scope == "no":
        db.data().put({**f, "pref_status": "declined"})
        return None
    p = preferences.add(actor, f["pref"]["statement"], f["pref"]["items"], scope, from_fb=fbid)
    db.data().put({**f, "pref_status": "saved", "prefid": p["prefid"]})
    if f.get("prop") and (pr := db.data().get(f"RECIPE#{rid}", f"PROP#{f['prop']}")) and pr.get("n"):
        _address(rid, pr["n"], p["prefid"])      # its variation already handles this preference
    return p


def _address(rid: str, n: int, prefid: str) -> None:
    t = db.data()
    if v := t.get(f"RECIPE#{rid}", f"V#{n:04d}"):
        t.put({**v, "prefs_addressed": list(dict.fromkeys([*(v.get("prefs_addressed") or []), prefid]))})


def inbox(actor: dict) -> list[dict]:
    out = []
    for row in db.data().query(f"PERSON#{actor['pid']}", "INBOX#", reverse=True, limit=50):
        m = db.data().get(f"RECIPE#{row['rid']}", "META")
        f = db.data().get(f"RECIPE#{row['rid']}", f"FB#{row['fbid']}")
        if not m or m.get("deleted") or not f or m["owner"] != actor["pid"]:
            continue
        p = people.get(row["by"])
        out.append({"rid": row["rid"], "title": m["title"], "fbid": row["fbid"], "text": f["text"], "at": f["at"],
                    "by": p["name"] if p else "Someone", "status": f["status"], "seen": row.get("seen", False)})
    return out


def unseen(actor: dict) -> int:
    return sum(1 for r in db.data().query(f"PERSON#{actor['pid']}", "INBOX#", reverse=True, limit=50)
               if not r.get("seen"))


def mark_seen(actor: dict, rid: str) -> None:
    t = db.data()
    for r in t.query(f"PERSON#{actor['pid']}", "INBOX#", reverse=True, limit=50):
        if r["rid"] == rid and not r.get("seen"):
            t.put({**r, "seen": True})


# ── drafts ──────────────────────────────────────────────────────────────────

def _prop(rid: str, propid: str) -> dict:
    p = db.data().get(f"RECIPE#{rid}", f"PROP#{propid}")
    if not p:
        raise NotFound("That suggestion is gone.")
    return p


def _owner(actor: dict, rid: str) -> dict:
    m, _ = recipes.require(actor, rid, "viewer")
    if m["owner"] != actor["pid"]:
        raise Forbidden(OWNER_ONLY)
    return m


def start_draft(actor: dict, rid: str, *, fbid: str | None = None, prefid: str | None = None,
                notify: dict | None = None) -> dict:
    """Owner asks for a variation from a piece of feedback or a house preference. Runs in the import worker."""
    from recipeagent import usage

    m = _owner(actor, rid)
    if bool(fbid) == bool(prefid):
        raise Invalid("Draft from one piece of feedback or one preference.")
    if fbid:
        f = _fb(rid, fbid)
        if f["status"] in ("drafting", "proposed"):
            raise Invalid("A variation for that feedback is already waiting.")
    else:
        preferences.get(actor, prefid)
    usage.check_draft(actor["pid"])
    propid = ids.new_id("pv")
    p = {"pk": f"RECIPE#{rid}", "sk": f"PROP#{propid}", "propid": propid, "rid": rid, "base": m["main"],
         "fbid": fbid, "prefid": prefid, "status": "drafting", "by": actor["pid"], "at": ids.now()}
    if notify:
        p["notify"] = notify
    db.data().put(p)
    if fbid:
        db.data().put({**_fb(rid, fbid), "status": "drafting", "prop": propid})
    usage.record(actor["pid"], drafts=1)
    _dispatch(rid, propid)
    return public(p)


def _dispatch(rid: str, propid: str) -> None:
    from recipeagent.settings import get_settings

    if not get_settings().is_aws:
        draft(rid, propid)
        return
    import boto3

    boto3.client("lambda").invoke(FunctionName=os.environ["IMPORT_WORKER"], InvocationType="Event",
                                  Payload=json.dumps({"variation": {"rid": rid, "propid": propid}}).encode())


def describe(doc: dict) -> str:
    """The recipe as the model sees it: ids for every ingredient and step, and how the steps are wired."""
    lines = [f"Title: {doc['title']}"]
    if (doc.get("servings") or {}).get("value"):
        lines.append(f"Servings: {doc['servings']['value']:g}")
    lines.append("Ingredients:")
    for i in doc["ingredients"]:
        lines.append(f"- {i['id']}: {_line(i)}  [aisle: {i.get('aisle') or 'other'}]")
    lines.append("Steps (inputs are the ingredients and earlier steps each step combines):")
    for s in doc["steps"]:
        extra = []
        if s.get("time"):
            extra.append(f"{s['time']['min']} min")
        if s.get("temp"):
            extra.append(f"{s['temp']['f']}°F")
        ins = f" inputs: {', '.join(s['inputs'])};" if s["inputs"] else ""
        lines.append(f"- {s['id']} ({s['kind']}):{ins} {s['action']} — {s['detail']}"
                     + (f" ({', '.join(extra)})" if extra else ""))
    if doc.get("notes"):
        lines.append("Notes: " + " | ".join(doc["notes"])[:1500])
    return "\n".join(lines)


def _house(pid: str) -> str:
    p = people.get(pid)
    if not p:
        return ""
    names = {x["pid"]: x["name"] for x in people.household_members(p["household"])}
    rows = db.data().query(f"HH#{p['household']}", "PREF#")
    return "\n".join(f"- {names.get(r['pid'], 'Household') if r.get('pid') else 'Household'}: {r['statement']}"
                     for r in rows)


def draft(rid: str, propid: str) -> dict:
    """Worker: ask the model for a diff, check it applies, store the preview. Safe to retry."""
    from recipeagent import llm, usage

    t = db.data()
    p = t.get(f"RECIPE#{rid}", f"PROP#{propid}")
    if not p or p["status"] != "drafting":
        return {"status": p and p["status"]}
    base = recipes.version(rid, p["base"])["doc"]
    f = t.get(f"RECIPE#{rid}", f"FB#{p['fbid']}") if p.get("fbid") else None
    if f:
        ask = f"<feedback>\n{f['text']}\n</feedback>"
    else:
        owner = people.get(p["by"]) or {"household": ""}
        pref = t.get(f"HH#{owner['household']}", f"PREF#{p['prefid']}") or {}
        hits = [i["item"] for i in base["ingredients"] if preferences.matches(pref.get("items") or [], i["item"])]
        who = (people.get(pref["pid"]) or {}).get("name", "someone") if pref.get("pid") else "the household"
        ask = (f"<house_preference>\n{pref.get('statement')} (for {who}). This recipe has: {', '.join(hits)}.\n"
               "Suggest the smallest change that respects it — a swap or a reduction. Leave `preference` empty."
               "\n</house_preference>")
    house = _house(p["by"])
    content = [{"type": "text", "text": f"<recipe>\n{describe(base)}\n</recipe>\n\n"
                                        + (f"<house_preferences>\n{house}\n</house_preferences>\n\n" if house else "")
                                        + ask}]
    try:
        if not usage.can_spend(p["by"]):
            raise llm.ModelError("Suggestions are paused for today (daily spending cap). Try again tomorrow.")
        res = llm.structured("variation", llm.prompt("variation"), content, SCHEMA, pid=p["by"])
    except llm.ModelError as e:
        p |= {"status": "failed", "error": str(e)}
        t.put(p)
        if f:
            t.put({**f, "status": "open"})
        _notify_ready(p)
        return {"status": "failed"}
    usage.record(p["by"], usd=res.cost_usd)
    data = res.data if isinstance(res.data, dict) else {}
    ops = [o for o in data.get("changes") or [] if isinstance(o, dict)][:20]
    _, applied, dropped = apply(base, ops)
    kept = [ops[a["i"]] for a in applied]
    p |= {"ops": kept, "preview": [{"label": a["label"], "reason": a["reason"]} for a in applied],
          "summary": _text(data.get("summary"), 120) or "", "status": "ready" if kept else "nothing",
          "model": res.model}
    t.put(p)
    if f:
        pref = data.get("preference") or {}
        items = preferences._clean_items(pref.get("items") or [])
        f = {**f, "status": "proposed" if kept else "noted"}
        if _text(pref.get("statement"), 120) and items:
            f |= {"pref": {"statement": _text(pref["statement"], 120), "items": items}, "pref_status": "asked"}
        t.put(f)
    log.info(json.dumps({"event": "variation_drafted", "rid": rid, "changes": len(kept), "dropped": len(dropped),
                         "model": res.model}))
    _notify_ready(p)
    return {"status": p["status"], "changes": len(kept)}


def _notify_ready(p: dict) -> None:
    if not (p.get("notify") or {}).get("slack"):
        return
    try:
        from recipeagent.slack import notify as slack_notify

        slack_notify.proposal_ready(p)
    except Exception:
        log.exception("proposal notify failed")


def public(p: dict) -> dict:
    out = {k: p.get(k) for k in ("propid", "base", "fbid", "prefid", "status", "summary", "error", "at", "n")}
    out["changes"] = p.get("preview") or []
    if p["status"] == "drafting":
        age = (datetime.now(UTC) - datetime.fromisoformat(p["at"])).total_seconds()
        if age > STALE_DRAFT_S:
            out |= {"status": "failed", "error": "That suggestion stopped partway. Try again."}
    return out


def proposals(actor: dict, rid: str) -> list[dict]:
    """The owner's open suggestions (drafting / ready / nothing / failed), newest first."""
    m, _ = recipes.require(actor, rid, "viewer")
    if m["owner"] != actor["pid"]:
        return []
    rows = [p for p in db.data().query(f"RECIPE#{rid}", "PROP#") if p["status"] in ("drafting", "ready", "failed",
                                                                                    "nothing")]
    return [public(p) for p in sorted(rows, key=lambda x: x["at"], reverse=True)[:10]]


def get_proposal(actor: dict, rid: str, propid: str) -> dict:
    _owner(actor, rid)
    return public(_prop(rid, propid))


def accept(actor: dict, rid: str, propid: str, skip: list | None = None) -> dict:
    """Owner accepts (some of) the changes → new version, which becomes main."""
    m = _owner(actor, rid)
    p = _prop(rid, propid)
    if p["status"] != "ready":
        raise Invalid("That suggestion can't be accepted any more.")
    try:
        skip_set = {int(x) for x in skip or []}
    except (TypeError, ValueError):
        raise Invalid("skip must be a list of change numbers.") from None
    if all(k in skip_set for k in range(len(p["ops"]))):
        raise Invalid("Keep at least one change, or discard the suggestion.")
    base = recipes.version(rid, p["base"])
    doc, applied, _ = apply(base["doc"], p["ops"], skip_set)
    if not applied:
        raise Conflict("The recipe changed since this was suggested and none of it applies now. Discard it and "
                       "ask again.")
    n = m["versions"] + 1
    addressed = [p["prefid"]] if p.get("prefid") else []
    f = db.data().get(f"RECIPE#{rid}", f"FB#{p['fbid']}") if p.get("fbid") else None
    if f and f.get("prefid"):
        addressed.append(f["prefid"])
    now = ids.now()
    v = {"pk": f"RECIPE#{rid}", "sk": f"V#{n:04d}", "n": n, "kind": "variation", "doc": doc,
         "created_by": actor["pid"], "created_at": now, "revision": 1, "history": [], "based_on": p["base"],
         "summary": p.get("summary") or "", "changes": [{"label": a["label"], "reason": a["reason"]} for a in applied],
         "propid": propid, "fbid": p.get("fbid"), "prefs_addressed": addressed}
    try:
        db.data().put_new(v)
    except db.Conflict:
        raise Conflict("Another version was just saved. Reload and try again.") from None
    _set_main(rid, n, versions=n, pinned=False)
    db.data().put({**p, "status": "accepted", "n": n, "decided_at": now})
    if f:
        db.data().put({**f, "status": "accepted"})
    return {"n": n, "changes": v["changes"]}


def discard(actor: dict, rid: str, propid: str) -> None:
    _owner(actor, rid)
    p = _prop(rid, propid)
    if p["status"] in ("accepted", "discarded"):
        return
    db.data().put({**p, "status": "discarded", "decided_at": ids.now()})
    if p.get("fbid") and (f := db.data().get(f"RECIPE#{rid}", f"FB#{p['fbid']}")):
        db.data().put({**f, "status": "discarded"})


# ── versions ────────────────────────────────────────────────────────────────

def _set_main(rid: str, n: int, *, versions: int | None = None, pinned: bool) -> None:
    from recipeagent.domain import ratings

    t = db.data()
    m = t.get(f"RECIPE#{rid}", "META")
    doc = recipes.version(rid, n)["doc"]
    m |= {"main": n, "pinned": pinned, "total_min": doc["times"]["total"]["min"], **recipes.index_fields(doc)}
    if versions:
        m["versions"] = versions
    m["revision"] = m.get("revision", 1) + 1
    t.put(m)
    recipes._refresh_entries(rid, {"total_min": m["total_min"], "fp": m["fp"],
                                   "ratings": ratings.main_map(rid, n)})


def pin(actor: dict, rid: str, n) -> None:
    """Owner makes another version main (it stays main until the owner accepts or pins something else)."""
    m = _owner(actor, rid)
    try:
        n = int(n)
    except (TypeError, ValueError):
        raise Invalid("Pick a version number.") from None
    recipes.version(rid, n)
    if n != m["main"]:
        _set_main(rid, n, pinned=n != m["versions"])


def versions(actor: dict, rid: str) -> list[dict]:
    from recipeagent.domain import ratings

    m, _ = recipes.require(actor, rid, "viewer")
    allowed = ratings.visible(actor, rid)
    out = []
    names: dict[str, str] = {}
    for v in db.data().query(f"RECIPE#{rid}", "V#"):
        rs = ratings.chips(actor, ratings.main_map(rid, v["n"]), allowed)
        by = v.get("created_by")
        if by not in names:
            p = people.get(by) if by else None
            names[by] = p["name"] if p else "Someone"
        out.append({"n": v["n"], "kind": v["kind"], "created_at": v["created_at"], "by": names[by],
                    "summary": v.get("summary") or ("Original import" if v["kind"] == "import" else ""),
                    "based_on": v.get("based_on"), "changes": v.get("changes") or [], "main": v["n"] == m["main"],
                    "ratings": rs})
    out.sort(key=lambda x: x["n"], reverse=True)
    return out
