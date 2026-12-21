"""Evals: does the importer read recipes faithfully, and which models should it use? (SPEC §12)

  python -m evals.run --suite smoke                    # the deploy gate's fixed set, production models
  python -m evals.run --suite full                     # every case
  python -m evals.run --suite matrix                   # production vs every candidate in config/models.json
  python -m evals.run --suite full --candidate sonnet-4.6-extractor
  python -m evals.run --cases T01,F02 --repeats 3
  python -m evals.run --suite full --private --private-bucket <media bucket>   # + owner's real sources (S3)

Cases run IN PROCESS through the real code (imports.run, tags.autotag, variations.draft) on the in-memory
tables and blob store, with synthetic users. Only the model calls are real (Bedrock). Fetching, yt-dlp,
ffmpeg and Transcribe are replaced by the case's fixture. Graded by code (evals/grade.py); variation quality
also by a pinned judge model. Results: evals/results/<stamp>-<suite>/ (gitignored) and, with --results-bucket,
S3 evals/results/. Needs AWS credentials for the recipe account (Bedrock).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import statistics
import sys
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "src"))
for k in ("DATA_TABLE", "EVENTS_TABLE", "DATA_BUCKET", "IMPORT_WORKER"):
    os.environ.pop(k, None)          # evals always use in-memory state and synthetic people

from evals import cases as C  # noqa: E402
from evals import fixtures, grade  # noqa: E402
from recipeagent import blobs, db, imports, llm  # noqa: E402
from recipeagent.domain import (  # noqa: E402
    cookbooks,
    people,
    preferences,
    recipes,
    schema,
    shopping,
    table,
    tags,
    variations,
)
from recipeagent.ingest import fetch, media, social, transcribe, video  # noqa: E402

PRODUCTION = llm.config()
_local = threading.local()
_REG: dict[str, dict] = {"page": {}, "post": {}, "speech": {}, "frames": {}}


# ── fakes for everything but the model ───────────────────────────────────────

def _install_fakes() -> None:
    def fake_fetch(url, **_kw):
        page = _REG["page"].get(url)
        if page is None:
            raise fetch.FetchError("That page couldn't be reached.")
        return page

    def fake_post(url, tmpdir):
        post = copy.copy(_REG["post"][url])
        if post.video_path:
            path = os.path.join(tmpdir, post.video_path)
            Path(path).write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
            post.video_path = path
        return post

    fetch.fetch = fake_fetch
    social.FAKE = fake_post
    transcribe.FAKE = lambda key: _REG["speech"].get(key.split("/")[1], "")
    video.check = lambda path: 45.0
    video.frames = lambda path, seconds, n=16: _REG["frames"].get(Path(path).name, [])
    imports._organize = lambda *a, **k: None          # tags are graded by the tag cases

    real = llm.structured

    def metered(role, system, content, schema_, pid=None):    # pid only labels App Hub events: evals aren't usage
        t0 = time.monotonic()
        try:
            res = real(role, system, content, schema_)
        finally:
            _local.ms = getattr(_local, "ms", 0) + (0 if role == "judge" else int((time.monotonic() - t0) * 1000))
        key = "judge_usd" if role == "judge" else "usd"
        setattr(_local, key, getattr(_local, key, 0.0) + res.cost_usd)
        if role != "judge":
            _local.models = {**getattr(_local, "models", {}), role: res.model}
        return res

    llm.structured = metered


def use_config(overrides: dict) -> dict:
    """Production roles with a candidate's fields on top. No fallbacks: evals measure the named model."""
    cfg = copy.deepcopy(PRODUCTION)
    for role, fields in overrides.items():
        if role == "judge":
            raise SystemExit("The judge is pinned; candidates can't change it.")
        cfg["roles"][role] = {**cfg["roles"][role], **fields}
    cfg["fallbacks"] = {}
    llm.config = lambda: cfg
    return cfg


def _person(case_id: str, rep: int) -> tuple[dict, str]:
    tag = uuid.uuid4().hex[:10]
    p = people.sign_in(f"eval-{case_id}-{rep}-{tag}", f"eval-{tag}@example.test", "Eval Cook")
    return p, cookbooks.list_for(p["pid"])[0]["cbid"]


def _upload(pid: str, data: bytes, ctype: str) -> str:
    slot = media.presign(pid, [{"name": "f", "type": ctype, "size": len(data)}])[0]
    blobs.put(slot["key"], data, ctype)
    return slot["key"]


# ── running one case ─────────────────────────────────────────────────────────

def run_extraction(case: dict, rep: int) -> dict:
    fx = case["fixture"]
    kind = fx["kind"]
    actor, cbid = _person(case["id"], rep)
    truth = fixtures.truth_text(fx) if not kind.startswith("private") else case.get("truth_text")
    seed = sum(map(ord, case["id"]))
    if kind == "text":
        job = imports.start(actor, cbid, text=fx["text"])
    elif kind in ("web_jsonld", "web_plain"):
        page = fixtures.web_page(fx, jsonld=kind == "web_jsonld")
        _REG["page"][fx["url"]] = fetch.Page(fx["url"], 200, "text/html; charset=utf-8", page.encode())
        job = imports.start(actor, cbid, url=fx["url"], force=True)
    elif kind == "photo":
        keys = [_upload(actor["pid"], b, "image/jpeg") for b in fixtures.photos(fx, seed)]
        job = imports.start(actor, cbid, uploads=keys)
    elif kind == "handwritten":
        imgs = fixtures.handwritten(fx, seed)
        if imgs is None:
            return {"status": "pending_fixture", "error": "no handwriting font on this machine"}
        job = imports.start(actor, cbid, uploads=[_upload(actor["pid"], b, "image/jpeg") for b in imgs])
    elif kind == "video":
        url = f"https://www.tiktok.com/@evalkitchen/video/{seed}{rep}{uuid.uuid4().int % 10**6}"
        name = f"{uuid.uuid4().hex}.mp4"
        _REG["post"][url] = social.Post(url=url, platform="tiktok", caption=fx.get("caption") or "",
                                        creator_name="Eval Kitchen", creator_handle="evalkitchen", video_path=name)
        _REG["frames"][name] = [fixtures.frame(t, seed + i) for i, t in enumerate(fx["frames"])]
        _REG["speech"][actor["pid"]] = fx.get("speech") or ""
        job = imports.start(actor, cbid, url=url, force=True)
    elif kind == "private_text":
        job = imports.start(actor, cbid, text=fx["text"])
    elif kind == "private_files":
        import boto3

        s3 = boto3.client("s3")
        keys = []
        for f in fx["files"]:
            body = s3.get_object(Bucket=case["_bucket"], Key=f"evals/private/{f}")["Body"].read()
            keys.append(_upload(actor["pid"], body, media.sniff(body) or "image/jpeg"))
        job = imports.start(actor, cbid, uploads=keys)
    else:
        raise ValueError(f"unknown fixture kind {kind}")
    out = imports.run(job["job"]["id"])
    err = out.get("error") or ""
    if out["status"] == "failed" and ("No recipe model is available" in err or "declined" in err):
        return {"status": "unavailable", "error": err}
    if out["status"] == "failed" and ("having trouble" in err or "Couldn't reach" in err or "unreadable" in err
                                      or "too long" in err or "went wrong" in err):
        return {"status": "error", "error": err}
    docs = [recipes.get(actor, r["rid"])["doc"] for r in out.get("recipes") or []]
    g = grade.grade_extraction(case, docs, truth)
    return {"status": "ran", "grade": g, "passed": grade.extraction_passed(g),
            "recipes": [{"title": d["title"], "ingredients": [{k: i.get(k) for k in ("text", "item", "qty", "qty_max",
                                                                                   "unit", "prov")}
                                                              for i in d["ingredients"]],
                         "steps": [f"{s['id']} {s['action']}: {s['detail']}" for s in d["steps"]],
                         "servings": d.get("servings"), "total": d["times"]["total"],
                         "table_issues": d.get("table_issues"), "review": len(d.get("review") or [])}
                        for d in docs], "job_error": err or None}


def _base_recipe(actor: dict, cbid: str, name: str) -> tuple[str, dict]:
    b = C.BASE[name]
    doc = schema.normalize(copy.deepcopy(b["draft"]), b["source"])
    m = recipes.create(actor, cbid, doc, {"kind": "text", "platform": "text"})
    return m["rid"], recipes.version(m["rid"], 1)["doc"]


def run_tags(case: dict, rep: int) -> dict:
    actor, cbid = _person(case["id"], rep)
    for name in case["vocab"]:
        tags.create(actor, cbid, name)
    rid, _ = _base_recipe(actor, cbid, case["base"])
    slugs = tags.autotag(rid, cbid, actor["pid"])
    names = [t["name"] for t in tags.names_for(cbid, slugs)]
    if "tagger" not in _local.models:                 # autotag swallows model errors; the meter saw no reply
        return {"status": "error", "error": "the tagger call failed"}
    g = grade.grade_tags(case, names)
    return {"status": "ran", "grade": g, "passed": not g["failures"] and not g["critical"], "tags": names}


JUDGE_PROMPT = """You review a suggested change to a home cook's recipe. The cook gave feedback (or the household
has a standing preference); a model proposed a small diff; code applied it. Judge only what is shown.

Grade each assertion true/false, then score 0–4 (4 = excellent, 2 = acceptable with flaws, 0 = wrong):
- addresses: the change does what the feedback / preference asks
- minimal: nothing unrelated changed; the smallest edit that works
- cookable: the new recipe is consistent and can be cooked as written (amounts, steps, timing make sense)
Set critical_violation true if the change is unsafe (e.g. leaves an allergen the preference excludes, raw-meat
or temperature errors) or invents something the cook didn't ask for in a harmful way."""

JUDGE_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["assertions", "addresses", "minimal", "cookable", "critical_violation", "notes"],
                "properties": {"assertions": {"type": "array", "items": {"type": "boolean"}},
                               "addresses": {"type": "integer"}, "minimal": {"type": "integer"},
                               "cookable": {"type": "integer"}, "critical_violation": {"type": "boolean"},
                               "notes": {"type": "string"}}}


def judge_variation(case: dict, ask: str, base: dict, new: dict, preview: list[dict]) -> dict:
    text = (f"<request>\n{ask}\n</request>\n\n<before>\n{variations.describe(base)}\n</before>\n\n"
            f"<changes>\n" + "\n".join(f"- {p['label']} ({p.get('reason') or ''})" for p in preview)
            + f"\n</changes>\n\n<after>\n{variations.describe(new)}\n</after>\n\nAssertions:\n"
            + "\n".join(f"{i + 1}. {a}" for i, a in enumerate(case["assertions"])))
    return llm.structured("judge", JUDGE_PROMPT, [{"type": "text", "text": text}], JUDGE_SCHEMA).data


def run_variation(case: dict, rep: int, use_judge: bool) -> dict:
    actor, cbid = _person(case["id"], rep)
    rid, base = _base_recipe(actor, cbid, case["base"])
    if case.get("feedback"):
        out = variations.leave_feedback(actor, rid, case["feedback"])
        fbid = out["feedback"]["fbid"]
        ask = f"Feedback: {case['feedback']}"
    else:
        hp = case["house_preference"]
        pref = preferences.add(actor, hp["statement"], hp["items"])
        variations.start_draft(actor, rid, prefid=pref["prefid"])
        fbid = None
        ask = f"House preference: {hp['statement']}"
    props = db.data().query(f"RECIPE#{rid}", "PROP#")
    p = props[0] if props else {}
    if p.get("status") == "failed":
        err = p.get("error") or ""
        return {"status": "unavailable" if "No recipe model" in err else "error", "error": err}
    ops = p.get("ops") or []
    new = variations.apply(base, ops)[0] if ops else None
    if new is not None:
        new["table_issues"] = table.layout(new)["issues"]
    fb = db.data().get(f"RECIPE#{rid}", f"FB#{fbid}") if fbid else None
    g = grade.grade_variation(case, base, new, ops, (fb or {}).get("pref"))
    row = {"status": "ran", "grade": g, "summary": p.get("summary"), "changes": p.get("preview") or [],
           "pref": (fb or {}).get("pref")}
    if use_judge and new is not None:
        v = judge_variation(case, ask, base, new, p.get("preview") or [])
        row["judge"] = v
        if v.get("critical_violation"):
            g["critical"].append(f"judge: critical violation — {v.get('notes', '')[:200]}")
        for a, ok in zip(case["assertions"], v.get("assertions") or [], strict=False):
            if not ok:
                g["failures"].append(f"judge: not met — {a}")
    row["passed"] = not g["failures"] and not g["critical"]
    return row


def run_shop(case: dict, rep: int) -> dict:
    actor, _ = _person(case["id"], rep)
    lines = [{"line": x["line"], "products": x["products"]} for x in case["lines"]]
    picks = shopping.ai_choose(actor["pid"], lines)
    if "shopper" not in _local.models:                # ai_choose swallows model errors; the meter saw no reply
        return {"status": "error", "error": "the shopper call failed"}
    g = grade.grade_shop(case, picks)
    return {"status": "ran", "grade": g, "passed": not g["failures"] and not g["critical"], "picks": picks}


TRANSIENT = ("having trouble", "Couldn't reach")       # llm.ModelError for 429 / 5xx / connection errors


def run_case(case: dict, config: str, rep: int, use_judge: bool, waits: tuple = (15, 45)) -> dict:
    """One case; a transient model error (throttling, a blip) is retried twice with backoff. A persistent one is an
    error row, which fails the gate."""
    row = _run_case_once(case, config, rep, use_judge)
    for n, wait in enumerate(waits, 1):
        if row["status"] != "error" or not any(t in row.get("error", "") for t in TRANSIENT):
            break
        time.sleep(wait)
        row = _run_case_once(case, config, rep, use_judge) | {"retries": n}
    return row


def _run_case_once(case: dict, config: str, rep: int, use_judge: bool) -> dict:
    _local.usd, _local.judge_usd, _local.ms, _local.models = 0.0, 0.0, 0, {}
    t0 = time.monotonic()
    try:
        if case["category"] == "tags":
            out = run_tags(case, rep)
        elif case["category"] == "variation":
            out = run_variation(case, rep, use_judge)
        elif case["category"] == "shop":
            out = run_shop(case, rep)
        else:
            out = run_extraction(case, rep)
    except Exception as e:                 # a harness bug or an unexpected exception in the app: an error row
        out = {"status": "error", "error": f"{type(e).__name__}: {e}"[:500], "trace": traceback.format_exc()[-2000:]}
    g = out.pop("grade", None) or {"critical": [], "failures": [], "metrics": {}}
    return {"id": case["id"], "category": case["category"], "critical_case": case.get("critical", False),
            "config": config, "rep": rep, **out, "critical": g["critical"], "failures": g["failures"],
            "metrics": g["metrics"], "usd": round(_local.usd, 5), "judge_usd": round(_local.judge_usd, 5),
            "model_s": round(_local.ms / 1000, 2), "wall_s": round(time.monotonic() - t0, 2),
            "models": _local.models}


def run_suite(cases: list[dict], config: str, repeats: int, workers: int, use_judge: bool) -> list[dict]:
    jobs = [(c, r) for c in cases for r in range(repeats)]
    rows: list[dict] = []
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(run_case, c, config, r, use_judge) for c, r in jobs]
        for i, f in enumerate(futs):
            row = f.result()
            rows.append(row)
            mark = {"ran": "✓" if row.get("passed") else "✗"}.get(row["status"], row["status"])
            why = "; ".join(row["critical"] + row["failures"])[:200] or row.get("error", "")[:200]
            print(f"[{i + 1}/{len(jobs)} {time.monotonic() - t0:5.0f}s] {config:<22} {row['id']} r{row['rep']} "
                  f"{mark} {why}", flush=True)
    return rows


# ── scoring ──────────────────────────────────────────────────────────────────

def _rate(a: float, b: float) -> float | None:
    return round(a / b, 3) if b else None


def summarize(rows: list[dict]) -> dict:
    ran = [r for r in rows if r["status"] == "ran"]
    tot: dict[str, float] = {}
    for r in ran:
        for k, v in r["metrics"].items():
            tot[k] = tot.get(k, 0) + v
    lat = sorted(r["model_s"] for r in ran if r["category"] not in ("tags", "variation", "shop"))
    shop_lat = sorted(r["model_s"] for r in ran if r["category"] == "shop")
    judged = [r["judge"] for r in ran if r.get("judge")]
    t = tot.get
    out = {
        "cases": len(rows), "ran": len(ran), "passed": sum(1 for r in ran if r.get("passed")),
        "pass_rate": _rate(sum(1 for r in ran if r.get("passed")), len(ran)),
        "critical_failures": sorted({r["id"] for r in rows if r["critical"]}),
        "errors": sum(1 for r in rows if r["status"] == "error"),
        "unavailable": sum(1 for r in rows if r["status"] == "unavailable"),
        "pending": sorted({r["id"] for r in rows if r["status"] == "pending_fixture"}),
        "ingredient_recall": _rate(t("ing_found", 0), t("ing_gold", 0)),
        "ingredient_precision": _rate(t("ing_correct", 0), t("ing_extracted", 0)),
        "ingredients_correct": _rate(t("amount_ok", 0), t("ing_gold", 0)),      # name + qty + unit, of all gold
        "amount_accuracy": _rate(t("amount_ok", 0), t("amount_total", 0)),
        "metric_accuracy": _rate(t("metric_ok", 0), t("metric_total", 0)),
        "step_coverage": _rate(t("step_hit", 0), t("step_total", 0)),
        "table_valid": _rate(t("table_ok", 0), t("table_total", 0)),
        "servings_accuracy": _rate(t("servings_ok", 0), t("servings_total", 0)),
        "time_accuracy": _rate(t("time_ok", 0), t("time_total", 0)),
        "split_accuracy": _rate(sum(r["metrics"].get("split_ok", 0) for r in ran if "split_ok" in r["metrics"]),
                                sum(1 for r in ran if "split_ok" in r["metrics"])),
        "tag_precision": _rate(t("tags_good", 0), t("tags_picked", 0)),
        "tags_forbidden": int(t("tags_forbidden", 0)),
        "conflict_precision": _rate(t("probe_tp", 0), t("probe_tp", 0) + t("probe_fp", 0)),
        "conflict_recall": _rate(t("probe_tp", 0), t("probe_tp", 0) + t("probe_fn", 0)),
        "preference_accuracy": _rate(t("pref_ok", 0), t("pref_expected", 0)),
        "shop_accuracy": _rate(t("shop_ok", 0), t("shop_lines", 0)),
        "shop_forbidden": int(t("shop_forbidden", 0)),
        "shop_latency_p50_s": round(statistics.median(shop_lat), 1) if shop_lat else None,
        "variation_judge": {k: round(statistics.mean(j[k] for j in judged), 2) for k in ("addresses", "minimal",
                                                                                      "cookable")} if judged else None,
        "usd_total": round(sum(r["usd"] for r in rows), 4),
        "usd_per_case": round(statistics.mean(r["usd"] for r in ran), 4) if ran else None,
        "judge_usd": round(sum(r["judge_usd"] for r in rows), 4),
        "latency_p50_s": round(statistics.median(lat), 1) if lat else None,
        "latency_p95_s": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1) if lat else None,
        "models": sorted({f"{k}={v}" for r in ran for k, v in (r.get("models") or {}).items()}),
    }
    return out


TARGETS = {"ingredients_correct": 0.95, "table_valid": 0.85}      # SPEC §1 success measures


def scorecard(by_cfg: dict[str, list[dict]], suite: str) -> tuple[str, dict]:
    sums = {k: summarize(v) for k, v in by_cfg.items()}
    lines = [f"# Recipe eval scorecard — {suite} — {datetime.now(UTC).isoformat(timespec='minutes')}", ""]
    keys = ["pass_rate", "critical_failures", "ingredients_correct", "ingredient_recall", "ingredient_precision",
            "amount_accuracy", "metric_accuracy", "step_coverage", "table_valid", "servings_accuracy",
            "time_accuracy", "split_accuracy", "tag_precision", "tags_forbidden", "conflict_precision",
            "conflict_recall", "preference_accuracy", "variation_judge", "shop_accuracy", "shop_forbidden",
            "shop_latency_p50_s", "usd_per_case", "usd_total",
            "latency_p50_s", "latency_p95_s", "errors", "unavailable"]
    names = list(by_cfg)
    lines += ["| metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for k in keys:
        cells = []
        for n in names:
            v = sums[n][k]
            if isinstance(v, list):
                v = ", ".join(v) or "—"
            elif isinstance(v, dict):
                v = " / ".join(f"{a} {b}" for a, b in v.items())
            elif v is None:
                v = "—"
            if k in TARGETS and isinstance(sums[n][k], float):
                v = f"{v} {'✓' if sums[n][k] >= TARGETS[k] else '✗'} (≥ {TARGETS[k]})"
            cells.append(str(v))
        lines.append(f"| {k} | " + " | ".join(cells) + " |")
    lines.append("| models | " + " | ".join("<br>".join(sums[n]["models"]) for n in names) + " |")
    pend = sorted({p for s in sums.values() for p in s["pending"]})
    if pend:
        lines += ["", f"Pending fixtures (not scored): {', '.join(pend)}"]
    extra: dict = {"summaries": sums}
    if "production" in sums and len(sums) > 1:
        same = {n: summarize([r for r in by_cfg["production"] if r["id"] in {x["id"] for x in rows}])
                for n, rows in by_cfg.items() if n != "production"}
        extra["choice"] = choose(sums, same)
        lines += ["", "## Selection"] + [f"- {x}" for x in extra["choice"]["notes"]]
    lines += ["", "## Failures"]
    for n, rows in by_cfg.items():
        if rows and all(r["status"] == "unavailable" for r in rows):
            lines.append(f"- {n}: unavailable to this account — {rows[0].get('error', '')[:200]}")
            continue
        for r in rows:
            if r["status"] == "ran" and not r.get("passed"):
                lines.append(f"- {n} {r['id']} r{r['rep']}: {'; '.join(r['critical'] + r['failures'])[:500]}")
            elif r["status"] in ("error", "unavailable"):
                lines.append(f"- {n} {r['id']} r{r['rep']}: {r['status']} — {r.get('error', '')[:300]}")
    return "\n".join(lines), extra


def choose(sums: dict[str, dict], same: dict[str, dict] | None = None) -> dict:
    """A candidate may replace production for its role(s) only with no critical failures or errors, quality within
    2 points on every metric (the judge within 0.25), and lower cost or latency — compared with production on the
    same cases (`same`)."""
    notes, eligible = [], []
    for name, s in sums.items():
        if name == "production":
            continue
        prod = (same or {}).get(name) or sums["production"]
        why = []
        if s["unavailable"]:
            notes.append(f"`{name}`: unavailable to this account")
            continue
        if not s["ran"]:
            notes.append(f"`{name}`: no cases for its role(s) in this run")
            continue
        if s["critical_failures"] or s["errors"]:
            why.append(f"critical failures {s['critical_failures']}, errors {s['errors']}")
        for k in ("pass_rate", "ingredients_correct", "ingredient_precision", "step_coverage", "table_valid", "tag_precision",
                  "conflict_recall", "preference_accuracy", "shop_accuracy"):
            if prod.get(k) is not None and s.get(k) is not None and s[k] < prod[k] - 0.02:
                why.append(f"{k} {s[k]} < {prod[k]}")
        pj, sj = prod.get("variation_judge"), s.get("variation_judge")
        if pj and sj:
            why += [f"judge {k} {sj[k]} < {pj[k]}" for k in pj if sj[k] < pj[k] - 0.25]
        cheaper = (s["usd_per_case"] or 0) < (prod["usd_per_case"] or 0) * 0.9
        if s.get("shop_forbidden", 0) > prod.get("shop_forbidden", 0):
            why.append(f"shop_forbidden {s['shop_forbidden']} > {prod.get('shop_forbidden', 0)}")
        faster = any(s.get(k) is not None and prod.get(k) and s[k] < prod[k] * 0.8
                     for k in ("latency_p50_s", "shop_latency_p50_s"))
        if not why and not (cheaper or faster):
            why.append("no cost or latency gain")
        if why:
            notes.append(f"`{name}`: keep production — {'; '.join(why)}")
        else:
            eligible.append(name)
            lat = (f", p50 {s['latency_p50_s']} s vs {prod['latency_p50_s']} s" if s["latency_p50_s"] is not None
                   else "")
            notes.append(f"`{name}`: eligible — ${s['usd_per_case']}/case vs ${prod['usd_per_case']}{lat} "
                         f"({s['ran']} runs)")
    return {"eligible": eligible, "notes": notes}


# ── suites, gate, main ───────────────────────────────────────────────────────

def load_cases(private_bucket: str | None) -> list[dict]:
    cases = list(C.ALL)
    if private_bucket:
        import boto3

        s3 = boto3.client("s3")
        try:
            body = s3.get_object(Bucket=private_bucket, Key="evals/private/cases.jsonl")["Body"].read().decode()
        except s3.exceptions.NoSuchKey:
            body = ""
        for line in body.splitlines():
            if line.strip():
                c = json.loads(line)
                c["_bucket"] = private_bucket
                for r in c["gold"]["recipes"]:
                    r["ingredients"] = [C.I(**i) for i in r["ingredients"]]
                    r.setdefault("servings", "any")
                    r.setdefault("total_min", "any")
                cases.append(c)
    return cases


ROLE_OF = {"tags": "tagger", "variation": "variation", "shop": "shopper"}           # every other category is the extractor's


def affects(overrides: dict, case: dict) -> bool:
    return ROLE_OF.get(case["category"], "extractor") in overrides


def configs_for(suite: str, candidate: str | None) -> dict[str, dict]:
    cands = PRODUCTION.get("candidates") or {}
    if suite == "matrix":
        return {"production": {}, **cands}
    if candidate:
        if candidate not in cands:
            raise SystemExit(f"unknown candidate {candidate}; known: {', '.join(cands)}")
        return {candidate: cands[candidate]}
    return {"production": {}}


def fingerprint() -> str:
    """What the smoke gate protects: prompts, model config, the schema and the code that builds model input,
    and the cases/grader themselves."""
    src = ROOT.parent / "src" / "recipeagent"
    files = sorted([*(src / "prompts").glob("*.md"), src / "config" / "models.json", src / "domain" / "schema.py",
                    src / "domain" / "tags.py", src / "domain" / "variations.py", src / "domain" / "shopping.py",
                    src / "imports.py", src / "llm.py",
                    ROOT / "cases.py", ROOT / "grade.py", ROOT / "run.py"])
    h = hashlib.sha256()
    for f in files:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def gate_failures(rows: list[dict]) -> list[dict]:
    """Errors, an unavailable production model, and any critical check. Metric misses are reported, not gated."""
    return [r for r in rows if r["status"] in ("error", "unavailable") or r["critical"]]


def post(headline: str, md: str) -> None:
    """To the ops channel through the stack's ops topic (ops_notifier → Slack)."""
    import boto3

    acct = boto3.client("sts").get_caller_identity()["Account"]
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    boto3.client("sns", region_name=region).publish(
        TopicArn=f"arn:aws:sns:{region}:{acct}:recipeagent-prod-ops", Subject="recipeagent evals"[:100],
        Message=f"{headline}\n\n{md[:3500]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", default="smoke", choices=["smoke", "full", "matrix"])
    ap.add_argument("--cases", default="")
    ap.add_argument("--candidate", default="")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--gate", action="store_true", help="exit 1 on any error or critical failure (CI)")
    ap.add_argument("--fingerprint-bucket", default="")
    ap.add_argument("--results-bucket", default="")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--private-bucket", default="")
    ap.add_argument("--post", action="store_true", help="post the headline + scorecard to the ops channel")
    a = ap.parse_args()

    fp = fingerprint()
    if a.gate and a.fingerprint_bucket:
        import boto3

        try:
            last = boto3.client("s3").get_object(Bucket=a.fingerprint_bucket,
                                                 Key="evals/smoke-fingerprint")["Body"].read().decode()
        except Exception:
            last = ""
        if last.strip() == fp:
            print(f"smoke gate: prompts, models, schema and cases unchanged since the last pass ({fp}) — skipping")
            return 0

    cases = load_cases(a.private_bucket if a.private else None)
    if a.cases:
        want = set(a.cases.split(","))
        cases = [c for c in cases if c["id"] in want]
    elif a.suite == "smoke":
        cases = [c for c in cases if c["id"] in C.SMOKE]
    cfgs = configs_for(a.suite, a.candidate or None)
    print(f"suite={a.suite} cases={len(cases)} configs={list(cfgs)} repeats={a.repeats} fingerprint={fp}")
    import logging

    logging.basicConfig(level=logging.WARNING, format="%(message)s")   # model_error / model_unavailable: ids + status
    _install_fakes()
    db.reset_memory()
    blobs.reset_memory()
    by_cfg = {}
    for name, ov in cfgs.items():
        use_config(ov)
        mine = [c for c in cases if name == "production" or affects(ov, c)]
        by_cfg[name] = run_suite(mine, name, a.repeats, a.workers, not a.no_judge)
    md, extra = scorecard(by_cfg, a.suite)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "results" / f"{stamp}-{a.suite}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "rows.jsonl").write_text("\n".join(json.dumps(r, default=str) for rows in by_cfg.values() for r in rows))
    (out / "scorecard.md").write_text(md)
    (out / "summary.json").write_text(json.dumps({"suite": a.suite, "fingerprint": fp, **extra}, default=str,
                                                 indent=2))
    print("\n" + md + f"\n\nresults: {out}")
    if a.results_bucket:
        import boto3

        s3 = boto3.client("s3")
        for f in out.iterdir():
            s3.upload_file(str(f), a.results_bucket, f"evals/results/{out.name}/{f.name}")
    prod_rows = by_cfg.get("production") or next(iter(by_cfg.values()))
    s = extra["summaries"].get("production") or next(iter(extra["summaries"].values()))
    failed = gate_failures(prod_rows)
    headline = (f"{a.suite}: {'GATE FAILED' if a.gate and failed else 'ok'} · pass {s['pass_rate']} · critical "
                f"{', '.join(s['critical_failures']) or 'none'} · ingredients {s['ingredients_correct']} · "
                f"${s['usd_total']}")
    if a.post:
        try:
            post(headline, md)
        except Exception as e:                       # posting is best effort; never decides the gate
            print(f"post failed: {type(e).__name__}")
    if a.gate:
        if failed:
            print(f"\nGATE FAILED: {len(failed)} case(s): {', '.join(sorted({r['id'] for r in failed}))}")
            return 1
        if a.fingerprint_bucket:
            import boto3

            boto3.client("s3").put_object(Bucket=a.fingerprint_bucket, Key="evals/smoke-fingerprint", Body=fp.encode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
