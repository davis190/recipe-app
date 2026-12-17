"""Daily report (reports.py): spend per person, activity, AWS bill, no emails."""

from datetime import date

import pytest

from recipeagent import db, reports, usage
from recipeagent.domain import cookbooks, people
from recipeagent.handlers import daily_report

TODAY = date(2026, 12, 18)


def _usage(day: str, pid: str, **counts):
    for sk in (f"PERSON#{pid}", "ALL"):
        r = db.events().get(f"USAGE#{day}", sk) or {"pk": f"USAGE#{day}", "sk": sk, "imports": 0, "drafts": 0, "usd": 0.0}
        for k, v in counts.items():
            r[k] = r.get(k, 0) + v
        db.events().put(r)


def _recipe(pid: str, rid: str, created: str, deleted=False):
    db.data().put({"pk": f"RECIPE#{rid}", "sk": "META", "owner": pid, "created_at": created, "deleted": deleted})


@pytest.fixture
def costs(monkeypatch):
    monkeypatch.setattr(reports, "FAKE_COSTS", lambda start, end: {
        "total": {"2026-12-01": 1.0, "2026-12-17": 0.5}, "bedrock": {"2026-12-17": 0.3}})


def test_report_spend_by_person_activity_and_bill(sign_in, costs, monkeypatch):
    monkeypatch.setenv("MONTHLY_BUDGET_USD", "20")
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    for x in (a, b, c):                                       # signed up last month
        db.data().put({**db.data().get(f"PERSON#{x['pid']}", "PROFILE"), "created_at": "2026-11-20T09:00:00+00:00"})
    people.add_family(a, "Mia")                                                 # no login: not a user
    cookbooks.share(a, cookbooks.create(a, "Family")["cbid"], "bo@example.test", "editor")
    _usage("2026-12-17", a["pid"], usd=0.42, imports=3, seen_web=1, carts=1)
    _usage("2026-12-12", a["pid"], usd=0.10, drafts=2, seen_web=1)
    _usage("2026-12-03", b["pid"], usd=0.05, seen_slack=1)
    _recipe(a["pid"], "r_1", "2026-12-17T10:00:00+00:00")
    _recipe(a["pid"], "r_2", "2026-11-01T10:00:00+00:00")
    _recipe(a["pid"], "r_3", "2026-12-17T10:00:00+00:00", deleted=True)
    text = reports.build(TODAY)
    assert "daily report for Thu Dec 17" in text
    assert "yesterday $0.50 (AI models $0.30) · month to date $1.50 (AI models $0.30) of $20 budget" in text
    assert "yesterday $0.42 · month to date $0.57" in text                        # the app's estimate
    assert "3 with a login" in text and "active yesterday 1" in text and "active in the last 7 days 1" in text
    assert "2 recipes" in text and "imports yesterday 3" in text and "carts sent 1" in text
    alex = next(ln for ln in text.splitlines() if ln.startswith("Alex"))
    assert "$0.42" in alex and "$0.52" in alex and "2/7" in alex and "2 +1" in alex and "today" not in alex
    assert "yesterday" in alex
    bo = next(ln for ln in text.splitlines() if ln.startswith("Bo"))
    assert "0/7" in bo and "$0.05" in bo and "15d ago" in bo and "(new)" not in bo and "/1s" in bo   # active by Slack earlier this month
    assert not any(ln.startswith("Cy") for ln in text.splitlines())
    assert "1 person has signed up but hasn't used it this month" in text
    assert "@example.test" not in text                                          # names only, never emails


def test_report_without_cost_explorer_and_new_signups(sign_in, monkeypatch):
    monkeypatch.setattr(reports, "FAKE_COSTS", lambda s, e: None)
    a = sign_in("Alexandra Longname", "alexandra@example.test")
    db.data().put({**db.data().get(f"PERSON#{a['pid']}", "PROFILE"), "created_at": "2026-12-17T09:00:00+00:00"})
    _usage("2026-12-17", a["pid"], seen_web=1)
    text = reports.build(TODAY)
    assert "*AWS bill* — unavailable right now" in text
    assert "Alexandra L (new)" in text and "1 new yesterday" in text


def test_seen_writes_once_per_day_and_channel(sign_in):
    a = sign_in("Alex")
    usage.seen(a["pid"], "web")
    usage.seen(a["pid"], "web")
    usage.seen(a["pid"], "slack")
    rows = [r for r in db.events().scan() if r["sk"] == f"PERSON#{a['pid']}"]
    assert len(rows) == 1 and rows[0]["seen_web"] == 1 and rows[0]["seen_slack"] == 1


def test_handler_posts_to_the_ops_channel(sign_in, costs, monkeypatch):
    posted = []
    monkeypatch.setattr(daily_report, "get_optional", lambda name: "C0OPS" if name == "slack/ops_channel" else None)
    monkeypatch.setattr(daily_report.api, "post", lambda ch, text, **kw: posted.append((ch, text)))
    assert daily_report.handler({"today": "2026-12-18"}, None) == {"ok": True}
    assert posted[0][0] == "C0OPS" and "daily report for Thu Dec 17" in posted[0][1]
    monkeypatch.setattr(daily_report, "get_optional", lambda name: None)
    assert daily_report.handler({}, None) == {"ok": False}
