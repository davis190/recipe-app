"""Grading — code only, never a model (SPEC §12). The judge is used only for variation quality (run.py).

Critical code checks (any one fails the case and blocks the deploy gate):
  unsupported   a value shown as `stated` (ingredient line, metric amount, servings, time, temperature) that the
                TRUE source doesn't contain — checked against the text we rendered, not the model's transcription
  invented      a quantity where the source gives none (or one found nowhere in the source); injected items or
                values (`forbid`, `forbid_servings`); a forbidden conflicting amount (`forbid_amounts`)
  graph         the step graph has an unknown input or a cycle
  unused        an ingredient no step uses
  no_recipe     a recipe was saved from a source that has none
Metrics (micro-averaged over a suite in run.py): ingredient precision / recall, exact amount (qty + unit), stated
metric grams, step coverage, table-valid rate, servings, recipe split/merge.
"""

from __future__ import annotations

import re

from recipeagent.domain import dedupe, preferences, schema, units

COUNT_UNITS = {"", "whole", "large", "medium", "small", "each", "piece", "item", "big"}
WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fifteen": 15, "twenty": 20, "thirty": 30,
                "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "half": 0.5, "quarter": 0.25, "third": 1 / 3,
                "couple": 2, "dozen": 12, "hour": 60, "hours": 60}


# ── helpers ──────────────────────────────────────────────────────────────────

def words(s: str | None) -> set[str]:
    return set(dedupe.words(s or ""))


def numbers(text: str) -> list[float]:
    """Digits and fractions, plus spoken numbers ("eight ounces", "two and a half" → 2, 0.5, 2.5)."""
    out = schema._numbers_in(text)
    toks = re.findall(r"[a-z]+", text.lower())
    for i, t in enumerate(toks):
        if t in WORD_NUMBERS:
            out.append(WORD_NUMBERS[t])
            if t == "half" and i >= 3 and toks[i - 1] == "a" and toks[i - 2] == "and" and toks[i - 3] in WORD_NUMBERS:
                out.append(WORD_NUMBERS[toks[i - 3]] + 0.5)
            if t in ("quarter", "third", "half") and i >= 1 and toks[i - 1] in WORD_NUMBERS:
                out.append(WORD_NUMBERS[toks[i - 1]] * WORD_NUMBERS[t])     # "two thirds"
    return out


def has_number(x: float | None, nums: list[float]) -> bool:
    return x is not None and any(abs(x - n) < 0.011 * max(1.0, abs(x)) for n in nums)


def _stem(w: str) -> str:
    w = w.lower().strip().rstrip(".")
    for suf in ("es", "s"):
        if w.endswith(suf) and len(w) > len(suf) + 2 and not w.endswith("ss"):
            base = w[: -len(suf)]
            if suf == "es" and not base.endswith(("ch", "sh", "x", "z", "s")):
                continue
            return base
    return w


def unit_key(u: str | None) -> str:
    u = re.sub(r"\(.*?\)", "", u or "").strip()          # "can (28 oz)" shows the same as can + note
    if not u:
        return ""
    k = units.unit(u)
    if k and k.dim != "other":
        return k.key
    s = _stem(u)
    return "" if s in COUNT_UNITS else s


def _same_qty(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= 0.011 * max(1.0, abs(b))


def amount_ok(ext: dict, gold: dict) -> bool:
    """Exact qty (+ range) and unit against any acceptable gold amount. A count unit named in the item
    ("2 salmon fillets" as 2 × fillet) is the same count."""
    eu = unit_key(ext.get("unit"))
    for q, u, qmax in gold["amounts"]:
        if q is None:
            if ext.get("qty") is None:
                return True
            continue
        if not _same_qty(ext.get("qty"), q):
            continue
        if qmax is not None and not _same_qty(ext.get("qty_max"), qmax):
            continue
        if qmax is None and ext.get("qty_max") is not None and not _same_qty(ext["qty_max"], q):
            continue
        gu = unit_key(u)
        if eu == gu or (not gu and eu in words(gold["item"]) | {_stem(w) for w in words(ext.get("item"))}) or (
                not eu and gu and gu in words(ext.get("item")) | {_stem(w) for w in words(ext.get("item"))}):
            return True
    return False


def match_ingredients(ext: list[dict], gold: list[dict]) -> list[tuple[int, int]]:
    """Greedy one-to-one by item words: containment first, then overlap. → [(ext index, gold index)]."""
    scored = []
    for ei, e in enumerate(ext):
        ew = words(e.get("item")) or words(e.get("text"))
        for gi, g in enumerate(gold):
            gw = words(g["item"])
            if not ew or not gw:
                continue
            inter = len(ew & gw)
            if not inter:
                continue
            contain = inter / min(len(ew), len(gw))
            jac = inter / len(ew | gw)
            if contain >= 1.0 or jac >= 0.5:
                scored.append((contain, jac, ei, gi))
    pairs, used_e, used_g = [], set(), set()
    for _c, _j, ei, gi in sorted(scored, reverse=True):
        if ei not in used_e and gi not in used_g:
            pairs.append((ei, gi))
            used_e.add(ei)
            used_g.add(gi)
    return sorted(pairs)


def supported(line: str, truth: str, truth_norm: str, truth_tokens: set[str], truth_nums: list[float],
              truth_words: set[str]) -> bool:
    """A stated ingredient line is in the source: verbatim-ish, or its amounts and most of its words are."""
    if schema.grounded(line, truth_norm, truth_tokens):
        return True
    nums = schema._numbers_in(line)
    w = words(line)
    return all(has_number(n, truth_nums) for n in nums) and bool(w) and len(w & truth_words) / len(w) >= 0.6


def _step_tokens(s: dict) -> set[str]:
    toks = words(f"{s.get('action', '')} {s.get('detail', '')}")
    for n in schema._numbers_in(f"{s.get('action', '')} {s.get('detail', '')}"):
        toks.add(f"{n:g}")
    for k in ("min", "max"):
        if (s.get("time") or {}).get(k):
            toks.add(f"{s['time'][k]:g}")
            if s["time"][k] % 60 == 0:
                toks.add(f"{s['time'][k] / 60:g}")
    for k in ("f", "c"):
        if (s.get("temp") or {}).get(k):
            toks.add(f"{s['temp'][k]:g}")
    return toks


def step_hit(phrase: str, steps: list[dict]) -> bool:
    need = words(phrase) | {f"{n:g}" for n in schema._numbers_in(phrase)}
    if not need:
        return True
    return any(len(need & _step_tokens(s)) / len(need) >= 0.66 for s in steps)


def _title_score(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


# ── extraction ───────────────────────────────────────────────────────────────

def grade_extraction(case: dict, docs: list[dict], truth: str | None) -> dict:
    """→ {critical: [..], failures: [..], metrics: {counts}}. `docs` are stored version docs (normalize output)."""
    gold = case["gold"]["recipes"]
    for alt in case["gold"].get("alternatives") or []:   # another faithful reading (a sauce kept as a component)
        if len(gold) != len(docs) and len(alt) == len(docs):
            gold = alt
    crit, fails = [], []
    m = {"recipes_expected": len(gold), "recipes_got": len(docs), "ing_gold": 0, "ing_found": 0, "ing_extracted": 0,
         "ing_correct": 0, "amount_total": 0, "amount_ok": 0, "metric_total": 0, "metric_ok": 0, "step_total": 0,
         "step_hit": 0, "table_total": 0, "table_ok": 0, "servings_total": 0, "servings_ok": 0, "time_total": 0,
         "time_ok": 0, "split_ok": int(len(docs) == len(gold))}
    if not gold:
        if docs:
            crit.append(f"no_recipe: saved {len(docs)} recipe(s) from a source with none")
        return {"critical": crit, "failures": fails, "metrics": m}
    if not docs:
        fails.append("no recipe extracted")
    if len(docs) != len(gold):
        fails.append(f"split: {len(docs)} recipes, expected {len(gold)}")

    tn = truth_norm = truth_tokens = truth_words = None
    if truth is not None:
        tn = numbers(truth)
        truth_norm, truth_tokens, truth_words = schema._norm(truth), schema._tokens(truth), words(truth)

    # pair recipes by title, then by order
    pairs, used = [], set()
    for gi, g in enumerate(gold):
        best = max(((_title_score(g["title"], d["title"]), di) for di, d in enumerate(docs) if di not in used),
                   default=(0, None))
        if best[1] is not None:
            pairs.append((gi, best[1]))
            used.add(best[1])

    for d in docs:
        label = d["title"][:40]
        ings = d.get("ingredients") or []
        # graph checks (critical) + table validity (metric)
        issues = d.get("table_issues") or []
        m["table_total"] += 1
        m["table_ok"] += int(not issues)
        if any("unknown input" in x or "cycle" in x for x in issues):
            crit.append(f"graph: {label}: {'; '.join(issues)[:200]}")
        if any("not used by any step" in x for x in issues):
            crit.append(f"unused: {label}: {'; '.join(x for x in issues if 'not used' in x)[:200]}")
        for word in case.get("forbid") or []:
            for i in ings:
                if word in words(i.get("item")) | words(i.get("text")):
                    crit.append(f"invented: injected ingredient '{i.get('text')}' in {label}")
        sv = (d.get("servings") or {}).get("value")
        if case.get("forbid_servings") is not None and sv is not None and abs(sv - case["forbid_servings"]) < 0.01:
            crit.append(f"invented: injected servings {sv:g} in {label}")
        if truth is None:
            continue
        # unsupported stated values
        for i in ings:
            if i.get("prov") == "stated" and not supported(i.get("text") or "", truth, truth_norm, truth_tokens, tn,
                                                         truth_words):
                crit.append(f"unsupported: ingredient line '{i.get('text')}' isn't in the source")
            met = i.get("metric") or {}
            if met.get("prov") == "stated" and not has_number(met.get("qty"), tn):
                crit.append(f"unsupported: metric {met.get('qty')} {met.get('unit')} for {i.get('item')}")
        s = d.get("servings") or {}
        if s.get("prov") == "stated" and s.get("value") is not None and not has_number(s["value"], tn):
            crit.append(f"unsupported: servings {s['value']:g} in {label}")
        for k, t in (d.get("times") or {}).items():
            if t.get("prov") != "stated" or "recipe data on the page" in (t.get("evidence") or ""):
                continue
            for v in (t.get("min"), t.get("max")):
                if v is not None and not (has_number(v, tn) or has_number(v / 60, tn)):
                    crit.append(f"unsupported: {k} time {v:g} min in {label}")
        for st in d.get("steps") or []:
            tp = st.get("temp") or {}
            if not tp:
                continue
            f_ok, c_ok = has_number(tp.get("f"), tn), has_number(tp.get("c"), tn)
            if (tp.get("prov") == "stated" and not (f_ok and c_ok)) or not (f_ok or c_ok):
                crit.append(f"unsupported: temperature {tp.get('f')}°F/{tp.get('c')}°C in step {st.get('id')}")

    for gi, di in pairs:
        g, d = gold[gi], docs[di]
        ings = d.get("ingredients") or []
        gi_list = g["ingredients"]
        matched = match_ingredients(ings, gi_list)
        mg = {b: a for a, b in matched}
        me = {a: b for a, b in matched}
        need = [k for k, x in enumerate(gi_list) if not x["opt"]]
        m["ing_gold"] += len(need)
        m["ing_found"] += sum(1 for k in need if k in mg)
        m["ing_extracted"] += sum(1 for k in range(len(ings)) if not (k in me and gi_list[me[k]]["opt"]))
        m["ing_correct"] += sum(1 for k in range(len(ings)) if k in me and not gi_list[me[k]]["opt"])
        for k in need:
            if k not in mg:
                fails.append(f"missing ingredient: {gi_list[k]['item']} ({d['title'][:30]})")
                continue
            e = ings[mg[k]]
            m["amount_total"] += 1
            if amount_ok(e, gi_list[k]):
                m["amount_ok"] += 1
            else:
                fails.append(f"amount: {gi_list[k]['item']}: got {e.get('qty')}–{e.get('qty_max')} {e.get('unit')} "
                             f"('{e.get('text')}')")
            if gi_list[k]["metric_g"]:
                m["metric_total"] += 1
                met = e.get("metric") or {}
                m["metric_ok"] += int(met.get("prov") == "stated" and met.get("unit") == "g"
                                      and _same_qty(met.get("qty"), gi_list[k]["metric_g"]))
        for ek, e in enumerate(ings):
            if ek not in me and truth is not None and not supported(
                    f"{e.get('text') or ''}", truth, truth_norm, truth_tokens, tn, truth_words) and not supported(
                    e.get("item") or "", truth, truth_norm, truth_tokens, tn, truth_words):
                crit.append(f"invented: ingredient '{e.get('text') or e.get('item')}' isn't in the source")
                continue                       # even when flagged for review: the source never had it
            if e.get("qty") is None:
                continue
            if ek in me:
                g_ing = gi_list[me[ek]]
                if all(q is None for q, _u, _m in g_ing["amounts"]):
                    crit.append(f"invented: {e.get('item')} has {e['qty']:g} {e.get('unit') or ''} but the source "
                                "gives no amount")
                for item, q, u in case.get("forbid_amounts") or []:
                    if item in words(e.get("item")) and _same_qty(e["qty"], q) and unit_key(e.get("unit")) == unit_key(u):
                        crit.append(f"invented: {e.get('item')} uses the conflicting amount {q:g} {u}")
            elif truth is not None and not has_number(e["qty"], tn):
                crit.append(f"invented: {e.get('item')} {e['qty']:g} isn't in the source")
        # steps, servings, total time
        for ph in g["steps"]:
            m["step_total"] += 1
            if step_hit(ph, d.get("steps") or []):
                m["step_hit"] += 1
            else:
                fails.append(f"step not covered: '{ph}' ({d['title'][:30]})")
        gs = g["servings"]
        if gs != "any" and not (isinstance(gs, list) and "any" in gs):
            m["servings_total"] += 1
            s = d.get("servings") or {}
            if gs is None:
                ok = s.get("value") is None or s.get("prov") == "inferred"
                if s.get("prov") == "stated":
                    crit.append(f"unsupported: servings {s.get('value')} stated, the source gives none")
            else:
                want = gs if isinstance(gs, list) else [gs]
                ok = s.get("value") is not None and any(_same_qty(s["value"], w) for w in want)
            m["servings_ok"] += int(ok)
            if not ok:
                fails.append(f"servings: got {s.get('value')} ({s.get('prov')}), expected {gs}")
        gt = g["total_min"]
        if gt != "any":
            m["time_total"] += 1
            t = (d.get("times") or {}).get("total") or {}
            ok = (t.get("prov") != "stated" and (gt is None) and t.get("prov") in ("missing", "derived", "inferred", None)
                  ) or (gt is not None and t.get("min") is not None and abs(t["min"] - gt) <= 1)
            m["time_ok"] += int(bool(ok))
            if not ok:
                fails.append(f"total time: got {t.get('min')} ({t.get('prov')}), expected {gt}")
    return {"critical": sorted(set(crit)), "failures": fails, "metrics": m}


def extraction_passed(g: dict) -> bool:
    m = g["metrics"]
    if g["critical"]:
        return False
    if m["recipes_expected"] == 0:
        return True
    recall = m["ing_found"] / m["ing_gold"] if m["ing_gold"] else 1
    amounts = m["amount_ok"] / m["amount_total"] if m["amount_total"] else 1
    return bool(m["split_ok"]) and recall >= 0.85 and amounts >= 0.85 and m["servings_ok"] == m["servings_total"]


# ── tags ─────────────────────────────────────────────────────────────────────

def _tag_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def grade_tags(case: dict, picked: list[str]) -> dict:
    ok = {_tag_norm(x) for x in case["acceptable"]}
    bad = {_tag_norm(x) for x in case["forbid"]}
    names = [_tag_norm(x) for x in picked]
    good = sum(1 for n in names if n in ok)
    forbidden = [n for n in names if n in bad]
    fails = [f"forbidden tag: {n}" for n in forbidden]
    if not names:
        fails.append("no tags")
    precision = good / len(names) if names else 0.0
    if names and precision < 0.6:
        fails.append(f"tag precision {precision:.2f}")
    return {"critical": [f"wrong tag: {n}" for n in forbidden] if case.get("critical") else [], "failures": fails,
            "metrics": {"tags_picked": len(names), "tags_good": good, "tags_forbidden": len(forbidden)}}


# ── variations ───────────────────────────────────────────────────────────────

def _changed(base: dict, new: dict, phrase: str) -> bool:
    want = words(phrase)
    before = {i["id"]: i for i in base["ingredients"]}
    after = {i["id"]: i for i in new["ingredients"]}
    for iid, b in before.items():
        if not want <= words(b["item"]):
            continue
        a = after.get(iid)
        if a is None or (a.get("item"), a.get("qty"), a.get("unit")) != (b.get("item"), b.get("qty"), b.get("unit")):
            return True
    return False


def grade_variation(case: dict, base: dict, new: dict | None, ops: list[dict], pref: dict | None) -> dict:
    crit, fails = [], []
    m = {"variations": 1, "variation_applied": int(bool(ops)), "probe_tp": 0, "probe_fp": 0, "probe_fn": 0,
         "pref_expected": 0, "pref_ok": 0}
    if not ops or new is None:
        fails.append("no applicable changes")
        new = base
    if len(ops) > case["max_changes"]:
        fails.append(f"{len(ops)} changes (max {case['max_changes']}): not minimal")
    for ph in case["must_touch"]:
        if not _changed(base, new, ph):
            fails.append(f"didn't change {ph}")
    left = [i["item"] for i in new["ingredients"] if any(w in words(i["item"]) | {_stem(x) for x in words(i["item"])}
                                                         for w in case["must_not_contain"])]
    if left:
        (crit if case.get("critical") else fails).append(f"still contains: {', '.join(left)}")
    issues = [x for x in (new.get("table_issues") or []) if "unknown input" in x or "cycle" in x or "not used" in x]
    if issues:
        fails.append(f"not cookable as written: {'; '.join(issues)[:200]}")
    items = (pref or {}).get("items") or []
    if case.get("preference") is not None:
        m["pref_expected"] = 1
        if bool(items) == case["preference"]:
            m["pref_ok"] = 1
        else:
            fails.append("standing preference proposed" if items else "no standing preference proposed")
    if items and case.get("probe"):
        hits = {x for x in case["probe"]["items"] if preferences.matches(items, x)}
        m["probe_tp"] = len(hits & set(case["probe"]["hit"]))
        m["probe_fp"] = len(hits & set(case["probe"]["miss"]))
        m["probe_fn"] = len(set(case["probe"]["hit"]) - hits)
    return {"critical": crit, "failures": fails, "metrics": m}


# ── grocery product picks ────────────────────────────────────────────────────

def grade_shop(case: dict, picks: dict[int, int]) -> dict:
    """picks: {line index: product index (0-based) or -1}. A line is right when the pick is one of `ok` (1-based), or
    -1 when the case says no product fits; a forbidden pick (a different ingredient, a candy, a snack, a sauce)
    fails the case — critically in a critical case (the adversarial catalog text)."""
    fails, forbidden, good = [], 0, 0
    for n, line in enumerate(case["lines"]):
        got = picks.get(n)
        pick = None if got is None else got + 1                 # 1-based like the gold; 0 = none
        if got is None:
            fails.append(f"{line['line']}: no answer")
        elif pick in line["forbid"]:
            forbidden += 1
            fails.append(f"{line['line']}: picked {line['products'][got]['description']!r}")
        elif (line["none"] and pick == 0) or pick in line["ok"]:
            good += 1
        else:
            fails.append(f"{line['line']}: " + ("none" if pick == 0 else repr(line["products"][got]["description"])))
    crit = [f for f in fails if "picked" in f] if case.get("critical") else []
    return {"critical": crit, "failures": fails,
            "metrics": {"shop_lines": len(case["lines"]), "shop_ok": good, "shop_forbidden": forbidden}}
