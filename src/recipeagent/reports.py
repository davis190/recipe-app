"""The daily report for the ops channel (SPEC §10): what the app spent and who is using it.

Spend comes from two places, shown side by side:
- the app's own estimate of model spend, per person (usage.py counters — the same numbers the daily caps use);
- AWS's bill from Cost Explorer (all services, Bedrock broken out). It lags by up to a day, and costs $0.01 a call
  (one call a day). `FAKE_COSTS` replaces it in tests.

Activity comes from the usage counters (imports, suggestions, grocery carts, active days — kept 40 days) and a scan
of the data table (people, cookbooks, recipes). Only people with a login count as users; family members without
one are part of someone's household. The report shows names, never emails, and goes only to the ops channel.
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from recipeagent import db, usage

log = logging.getLogger()
FAKE_COSTS: Callable[[date, date], dict | None] | None = None
MAX_ROWS = 25


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(n) for n in range((end - start).days + 1)]


def aws_costs(start: date, end: date) -> dict | None:
    """{"total": {iso day: usd}, "bedrock": {iso day: usd}} for start..end inclusive, or None if unavailable."""
    if FAKE_COSTS is not None:
        return FAKE_COSTS(start, end)
    try:
        import boto3

        ce = boto3.client("ce", region_name="us-east-1")
        out: dict = {"total": defaultdict(float), "bedrock": defaultdict(float)}
        kw = {"TimePeriod": {"Start": start.isoformat(), "End": (end + timedelta(1)).isoformat()},
              "Granularity": "DAILY", "Metrics": ["UnblendedCost"], "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}]}
        while True:
            r = ce.get_cost_and_usage(**kw)
            for day in r["ResultsByTime"]:
                d = day["TimePeriod"]["Start"]
                for g in day.get("Groups", []):
                    usd = float(g["Metrics"]["UnblendedCost"]["Amount"])
                    out["total"][d] += usd
                    if "bedrock" in g["Keys"][0].lower() or "claude" in g["Keys"][0].lower():
                        out["bedrock"][d] += usd
            if not r.get("NextPageToken"):
                return out
            kw["NextPageToken"] = r["NextPageToken"]
    except Exception as e:
        log.warning(f"cost explorer unavailable: {type(e).__name__}")
        return None


def _snapshot() -> dict:
    """People with a login, and what they own, from one scan of the data table."""
    people: dict[str, dict] = {}
    recipes: list[dict] = []
    cbs: dict[str, dict] = {}
    members: dict[str, set] = defaultdict(set)
    for r in db.data().scan():
        pk, sk = r["pk"], r["sk"]
        if pk.startswith("PERSON#") and sk == "PROFILE" and r.get("status") == "active" and r.get("sub"):
            people[r["pid"]] = r
        elif pk.startswith("RECIPE#") and sk == "META" and not r.get("deleted"):
            recipes.append(r)
        elif pk.startswith("CB#") and sk == "META":
            cbs[pk[3:]] = r
        elif pk.startswith("CB#") and sk.startswith("MEMBER#"):
            members[pk[3:]].add(sk[7:])
    return {"people": people, "recipes": recipes, "cookbooks": cbs, "members": members}


def _money(x: float) -> str:
    return f"${x:.2f}" if x >= 0.005 or x == 0 else "<$0.01"


def _ago(d: date | None, today: date) -> str:
    if d is None:
        return "—"
    n = (today - d).days
    return "today" if n == 0 else "yesterday" if n == 1 else f"{n}d ago"


def build(today: date | None = None) -> str:
    """Slack mrkdwn for the report on `today - 1` (UTC)."""
    today = today or datetime.now(UTC).date()
    yday = today - timedelta(1)
    month0 = yday.replace(day=1)
    week = _days(yday - timedelta(6), yday)
    span = _days(min(month0, week[0]), today)                 # usage rows we need (today only for "last seen")
    usage_by_day = {d: {r["sk"]: r for r in usage.day_rows(d.isoformat())} for d in span}
    snap = _snapshot()

    def row(d: date, pid: str) -> dict:
        return usage_by_day[d].get(f"PERSON#{pid}") or {}

    def active(r: dict) -> bool:
        return bool(r.get("seen_web") or r.get("seen_slack") or r.get("imports") or r.get("drafts") or r.get("carts"))

    mtd_days = _days(month0, yday)
    stats = []
    for pid, p in snap["people"].items():
        mine = [r for r in snap["recipes"] if r.get("owner") == pid]
        owned = [c for c in snap["cookbooks"].values() if c.get("owner") == pid]
        shared = [cb for cb, m in snap["members"].items() if pid in m and len(m) > 1]
        seen = [d for d in span if active(row(d, pid))]
        s = {
            "pid": pid, "name": p.get("name") or "(no name)",
            "new": (p.get("created_at") or "")[:10] == yday.isoformat(),
            "usd_y": row(yday, pid).get("usd", 0),
            "usd_7": sum(row(d, pid).get("usd", 0) for d in week),
            "usd_m": sum(row(d, pid).get("usd", 0) for d in mtd_days),
            "imports_7": sum(row(d, pid).get("imports", 0) for d in week),
            "drafts_7": sum(row(d, pid).get("drafts", 0) for d in week),
            "carts_7": sum(row(d, pid).get("carts", 0) for d in week),
            "days_7": sum(1 for d in week if active(row(d, pid))),
            "last": max(seen) if seen else None,
            "recipes": len(mine),
            "recipes_7": sum(1 for r in mine if (r.get("created_at") or "")[:10] >= week[0].isoformat()),
            "cookbooks": len(owned), "shared": len(shared),
        }
        stats.append(s)

    all_y = usage_by_day[yday].get("ALL") or {}
    est_y = all_y.get("usd", 0.0)
    est_m = sum((usage_by_day[d].get("ALL") or {}).get("usd", 0.0) for d in mtd_days)
    users = len(stats)
    active_y = sum(1 for s in stats if active(row(yday, s["pid"])))
    active_7 = sum(1 for s in stats if s["days_7"])
    new_y = sum(1 for s in stats if s["new"])

    lines = [f":bar_chart: *Recipes — daily report for {yday.strftime('%a %b %-d')}*", ""]
    costs = aws_costs(month0, yday)
    budget = os.environ.get("MONTHLY_BUDGET_USD")
    if costs:
        bill_y, bed_y = costs["total"].get(yday.isoformat(), 0.0), costs["bedrock"].get(yday.isoformat(), 0.0)
        bill_m, bed_m = sum(costs["total"].values()), sum(costs["bedrock"].values())
        lines.append(f"*AWS bill* — yesterday {_money(bill_y)} (AI models {_money(bed_y)}) · month to date "
                     f"{_money(bill_m)} (AI models {_money(bed_m)})" + (f" of ${budget} budget" if budget else "")
                     + " _(Cost Explorer; yesterday can still be filling in)_")
    else:
        lines.append("*AWS bill* — unavailable right now")
    lines.append(f"*App's AI spend estimate* — yesterday {_money(est_y)} · month to date {_money(est_m)} "
                 f"_(per-person numbers below; the AWS bill is the real one)_")
    lines.append(f"*People* — {users} with a login · {new_y} new yesterday · active yesterday {active_y} · "
                 f"active in the last 7 days {active_7}")
    lines.append(f"*Content* — {len(snap['recipes'])} recipes · {len(snap['cookbooks'])} cookbooks "
                 f"({sum(1 for m in snap['members'].values() if len(m) > 1)} shared) · imports yesterday "
                 f"{all_y.get('imports', 0)} · suggestions {all_y.get('drafts', 0)} · carts sent {all_y.get('carts', 0)}")

    used = [s for s in stats if s["days_7"] or s["usd_m"] or s["recipes"]]
    idle = users - len(used)
    used.sort(key=lambda s: (-s["usd_m"], -s["days_7"], -s["recipes"], s["name"]))
    if used:
        head = f"{'person':<18}{'yday':>7}{'7d':>7}{'month':>8}{'days':>5}{'imp':>5}{'sug':>5}{'cart':>5}" \
               f"{'recipes':>9}{'books':>6}  last seen"
        body = [f"{(s['name'][:11] + ' (new)' if s['new'] else s['name'])[:17]:<18}{_money(s['usd_y']):>7}{_money(s['usd_7']):>7}"
                f"{_money(s['usd_m']):>8}{s['days_7']:>4}/7{s['imports_7']:>5}{s['drafts_7']:>5}{s['carts_7']:>5}"
                f"{str(s['recipes']) + (f' +{s['recipes_7']}' if s['recipes_7'] else ''):>9}"
                f"{str(s['cookbooks']) + (f'/{s["shared"]}s' if s['shared'] else ''):>6}  {_ago(s['last'], today)}"
                for s in used[:MAX_ROWS]]
        lines += ["", "*By person* (spend = app estimate; days/imp/sug/cart = last 7 days; recipes +new this week; "
                      "books owned/shared in)", "```" + "\n".join([head, *body]) + "```"]
        if len(used) > MAX_ROWS:
            lines.append(f"…and {len(used) - MAX_ROWS} more active people.")
    if idle:
        lines.append(f"{idle} {'person has' if idle == 1 else 'people have'} signed up but hasn't used it this month.")
    return "\n".join(lines)
