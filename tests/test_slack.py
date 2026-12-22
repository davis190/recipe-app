"""Slack: signature + routing at ingress, message rules, channel links, cards with the table image, buttons."""

import hashlib
import hmac
import json
import time
import urllib.parse
from pathlib import Path

import pytest

from recipeagent import card, llm
from recipeagent.domain import cookbooks, people, recipes, render, schema
from recipeagent.handlers import ops_notifier, slack_ingress, slack_worker
from recipeagent.slack import api, links

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())
TEAM = "T0TEAM"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200


class FakeSlack:
    def __init__(self):
        self.calls = []
        self.emails = {"U1": "alex@example.test", "U2": "bo@example.test"}

    def call(self, method, payload):
        self.calls.append((method, payload))
        if method == "users.info":
            u = payload["user"]
            return {"user": {"id": u, "profile": {"email": self.emails.get(u), "real_name": u}}}
        if method == "files.getUploadURLExternal":
            return {"upload_url": "https://files.slack.com/upload/x", "file_id": "F123"}
        if method == "files.completeUploadExternal":
            return {"files": [{"id": payload["files"][0]["id"]}]}
        if method == "chat.postMessage":
            return {"ts": "999.1"}
        return {}

    def download(self, url):
        return JPEG

    def sent(self, method):
        return [p for m, p in self.calls if m == method]


@pytest.fixture
def slack(monkeypatch):
    f = FakeSlack()
    monkeypatch.setattr(api, "FAKE", f)
    monkeypatch.setenv("RECIPEAGENT_SLACK_SIGNING_SECRET", "s3cret")
    monkeypatch.setenv("RECIPEAGENT_SLACK_TEAM_ID", TEAM)
    from recipeagent import secrets

    secrets.get_secret.cache_clear()
    monkeypatch.setattr(llm, "FAKE", lambda *a: json.loads(json.dumps(DRAFT)) | {"transcript": SOURCE})
    slack_ingress.SENT.clear()
    yield f
    secrets.get_secret.cache_clear()


def signed(body: str, content_type: str, secret="s3cret", ts=None):
    ts = str(ts or int(time.time()))
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:{body}".encode(), hashlib.sha256).hexdigest()
    return {"headers": {"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig, "Content-Type": content_type},
            "body": body}


def event(ev: dict, team=TEAM) -> dict:
    return signed(json.dumps({"type": "event_callback", "team_id": team, "event": ev}), "application/json")


def msg(text="", channel="D1", user="U1", ts="100.1", files=None):
    return {"kind": "message", "team": TEAM, "channel": channel, "user": user, "ts": ts, "text": text,
            "files": files or []}


def run(m):
    return slack_worker.handler({"Records": [{"messageId": "1", "body": json.dumps(m)}]}, None)


# ── ingress ──────────────────────────────────────────────────────────────────

def test_ingress_rejects_bad_signatures_and_old_timestamps(slack):
    assert slack_ingress.handler(signed("{}", "application/json", secret="wrong"), None)["statusCode"] == 401
    assert slack_ingress.handler(signed("{}", "application/json", ts=int(time.time()) - 3600), None)["statusCode"] == 401
    r = slack_ingress.handler(signed(json.dumps({"type": "url_verification", "challenge": "abc"}), "application/json"), None)
    assert json.loads(r["body"]) == {"challenge": "abc"}


def test_ingress_before_setup_finishes(slack, monkeypatch):
    """No slack/team_id yet: the URL check still passes and events are dropped with a 200, not a 500."""
    from recipeagent import secrets

    monkeypatch.delenv("RECIPEAGENT_SLACK_TEAM_ID")
    secrets.get_secret.cache_clear()
    r = slack_ingress.handler(signed(json.dumps({"type": "url_verification", "challenge": "abc"}), "application/json"), None)
    assert json.loads(r["body"]) == {"challenge": "abc"}
    ev = {"type": "message", "channel": "D1", "user": "U1", "ts": "1.1", "text": "https://x.test"}
    assert slack_ingress.handler(event(ev), None)["statusCode"] == 200
    assert slack_ingress.SENT == []


def test_ingress_keeps_top_level_human_messages_once(slack):
    ev = {"type": "message", "channel": "C1", "user": "U1", "ts": "1.1", "text": "https://x.test"}
    assert slack_ingress.handler(event(ev), None)["statusCode"] == 200
    assert slack_ingress.handler(event(ev), None)["statusCode"] == 200            # Slack retry → duplicate
    for ignored in ({**ev, "ts": "1.2", "bot_id": "B1"}, {**ev, "ts": "1.3", "subtype": "message_changed"},
                    {**ev, "ts": "1.4", "thread_ts": "1.1"}):
        slack_ingress.handler(event(ignored), None)
    slack_ingress.handler(event({**ev, "ts": "1.5"}, team="TOTHER"), None)          # other workspace
    assert [m["ts"] for m in slack_ingress.SENT] == ["1.1"]


def test_ingress_slash_and_buttons(slack):
    form = urllib.parse.urlencode({"command": "/recipe", "text": "status", "team_id": TEAM, "user_id": "U1",
                                   "channel_id": "C1", "trigger_id": "t1", "response_url": "https://hooks.slack.com/x"})
    assert slack_ingress.handler(signed(form, "application/x-www-form-urlencoded"), None)["statusCode"] == 200
    payload = {"type": "block_actions", "team": {"id": TEAM}, "user": {"id": "U1"}, "channel": {"id": "C1"},
               "message": {"ts": "5.5"}, "actions": [{"action_id": "show_list", "value": "r_1", "action_ts": "9"},
                                                     {"action_id": "open_recipe", "action_ts": "9"}]}
    body = urllib.parse.urlencode({"payload": json.dumps(payload)})
    slack_ingress.handler(signed(body, "application/x-www-form-urlencoded"), None)
    assert [m["kind"] for m in slack_ingress.SENT] == ["slash", "action"]
    assert slack_ingress.SENT[1]["thread_ts"] == "5.5"


# ── worker ───────────────────────────────────────────────────────────────────

def test_dm_link_imports_to_my_recipes_and_posts_card_with_table(slack, monkeypatch):
    from recipeagent.ingest import fetch

    page = "<html><body><h1>Brownies</h1><pre>" + SOURCE + "</pre></body></html>"
    monkeypatch.setattr(fetch, "fetch", lambda url: fetch.Page(url, 200, "text/html", page.encode()))
    run(msg("check this <https://example.test/brownies|brownies>"))
    alex = people.by_email("alex@example.test")
    mine = cookbooks.list_for(alex["pid"])[0]
    assert mine["name"] == "My recipes" and len(recipes.list_in(alex, mine["cbid"])) == 1
    card = [p for p in slack.sent("chat.postMessage") if p.get("blocks")][-1]
    assert card["thread_ts"] == "100.1"
    kinds = [b["type"] for b in card["blocks"]]
    assert kinds[:3] == ["header", "context", "image"] and card["blocks"][2]["slack_file"] == {"id": "F123"}
    reacts = [(m, p["name"]) for m, p in slack.calls if m.startswith("reactions.")]
    assert reacts == [("reactions.add", "hourglass_flowing_sand"), ("reactions.remove", "hourglass_flowing_sand"),
                      ("reactions.add", "white_check_mark")]


def test_failed_import_reports_in_thread(slack, monkeypatch):
    monkeypatch.setattr(llm, "FAKE", lambda *a: {"recipes": [], "no_recipe_reason": "That's a shopping list."})
    run(msg("eggs\nmilk\nbread\nbutter\nflour and some more words to make this long enough to import" * 3))
    assert slack.sent("chat.postMessage")[-1]["text"] == "That's a shopping list."
    assert ("reactions.add", "x") in [(m, p.get("name")) for m, p in slack.calls]


def test_photos_in_one_message_are_one_import(slack):
    files = [{"id": f"F{i}", "name": f"p{i}.jpg", "mimetype": "image/jpeg", "size": 300,
              "url_private_download": f"https://files.slack.com/p{i}.jpg"} for i in range(3)]
    run(msg(files=files))
    alex = people.by_email("alex@example.test")
    rs = recipes.list_in(alex, cookbooks.list_for(alex["pid"])[0]["cbid"])
    assert len(rs) == 1 and recipes.get(alex, rs[0]["rid"])["meta"]["source"]["kind"] == "photo"


def test_short_dm_gets_help_and_short_channel_chatter_is_ignored(slack):
    run(msg("hi"))
    assert "Send me a recipe" in slack.sent("chat.postMessage")[-1]["text"]
    n = len(slack.calls)
    run(msg("lol", channel="C1"))
    assert len(slack.calls) == n


def test_unlinked_channel_hints_once_then_link_and_import(slack):
    run(msg("<https://example.test/a>", channel="C1"))
    run(msg("<https://example.test/b>", channel="C1", ts="100.2"))
    hints = [p for p in slack.sent("chat.postMessage") if "isn't linked" in p["text"]]
    assert len(hints) == 1
    alex = people.by_email("alex@example.test")
    cookbooks.create(alex, "Family Dinners")
    run({"kind": "slash", "team": TEAM, "channel": "C1", "user": "U1", "text": "link family",
         "response_url": "https://hooks.slack.com/x"})
    assert links.linked(TEAM, "C1") == next(c["cbid"] for c in cookbooks.list_for(alex["pid"]) if c["name"] == "Family Dinners")
    assert "Linked to" in slack.sent("response_url")[-1]["text"]


def test_viewers_cannot_link_or_import(slack):
    alex = people.sign_in("g-alex", "alex@example.test", "Alex")
    cb = cookbooks.create(alex, "Holidays")
    cookbooks.share(alex, cb["cbid"], "bo@example.test", "viewer")
    run({"kind": "slash", "team": TEAM, "channel": "C2", "user": "U2", "text": "link Holidays",
         "response_url": "https://hooks.slack.com/x"})
    assert "only view" in slack.sent("response_url")[-1]["text"]
    links.link(TEAM, "C2", alex, "Holidays")
    run(msg("<https://example.test/c>", channel="C2", user="U2"))
    assert "editor" in slack.sent("chat.postEphemeral")[-1]["text"]


def test_slack_user_and_web_login_are_the_same_person(slack):
    run({"kind": "slash", "team": TEAM, "channel": "D1", "user": "U1", "text": "status",
         "response_url": "https://hooks.slack.com/x"})
    via_slack = people.by_email("alex@example.test")
    assert people.sign_in("google-sub", "alex@example.test", "Alex")["pid"] == via_slack["pid"]


def test_show_list_button_and_duplicate_flow(slack, monkeypatch):
    from recipeagent.ingest import fetch

    page = "<html><body><pre>" + SOURCE + "</pre></body></html>"
    monkeypatch.setattr(fetch, "fetch", lambda url: fetch.Page(url, 200, "text/html", page.encode()))
    run(msg("<https://example.test/brownies>"))
    alex = people.by_email("alex@example.test")
    rid = recipes.list_in(alex, cookbooks.list_for(alex["pid"])[0]["cbid"])[0]["rid"]
    run({"kind": "action", "team": TEAM, "channel": "D1", "user": "U1", "action_id": "show_list", "value": rid,
         "message_ts": "999.1", "thread_ts": "100.1", "response_url": "https://hooks.slack.com/x"})
    assert "*Ingredients*" in slack.sent("chat.postMessage")[-1]["text"]
    run(msg("<https://example.test/brownies>", ts="100.9"))
    dup = slack.sent("chat.postMessage")[-1]
    assert dup["blocks"][-1]["elements"][0]["action_id"] == "import_anyway"
    run({"kind": "action", "team": TEAM, "channel": "D1", "user": "U1", "action_id": "import_anyway",
         "value": dup["blocks"][-1]["elements"][0]["value"], "message_ts": "999.2", "thread_ts": "100.9",
         "response_url": "https://hooks.slack.com/x"})
    assert len(recipes.list_in(alex, cookbooks.list_for(alex["pid"])[0]["cbid"])) == 2


def test_table_png_renders():
    doc = schema.normalize(DRAFT["recipes"][0], SOURCE)
    data = card.table_png(render.view(doc))
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 10_000


def test_ops_notifier_formats_and_routes(slack, monkeypatch):
    alarm = json.dumps({"AlarmName": "recipeagent-prod-web-api-errors", "NewStateValue": "ALARM",
                        "NewStateReason": "Threshold crossed", "AlarmDescription": "Web API Lambda errors"})
    ops_notifier.handler({"Records": [{"Sns": {"Subject": "ALARM", "Message": alarm}}]}, None)
    assert slack.sent("chat.postMessage") == []                     # no ops channel configured yet
    monkeypatch.setenv("RECIPEAGENT_SLACK_OPS_CHANNEL", "C0OPS")
    ops_notifier.handler({"Records": [{"Sns": {"Subject": "ALARM", "Message": alarm}}]}, None)
    posted = slack.sent("chat.postMessage")[-1]
    assert posted["channel"] == "C0OPS" and "web-api-errors" in posted["text"]
    ok = ops_notifier.format_message("recipeagent evals", "smoke: ok · pass 1.0\n\n| metric | production |")
    bad = ops_notifier.format_message("recipeagent evals", "smoke: GATE FAILED · critical P01\n\n| metric |")
    assert ok.startswith(":test_tube: *Evals* — smoke: ok") and "| metric |" in ok
    assert bad.startswith(":rotating_light:")


# ── phase 5: tags on the card, rate, cook next, search ──────────────────────

def test_card_has_tags_rate_and_cook_next(slack, monkeypatch):
    from recipeagent.ingest import fetch

    page = "<html><body><pre>" + SOURCE + "</pre></body></html>"
    monkeypatch.setattr(fetch, "fetch", lambda url: fetch.Page(url, 200, "text/html", page.encode()))
    monkeypatch.setitem(llm.FAKE_ROLES, "tagger", lambda *a: {"tags": [
        {"name": "dessert", "existing": False, "reason": "sweet"}]})
    run(msg("<https://example.test/brownies>"))
    alex = people.by_email("alex@example.test")
    cbid = cookbooks.list_for(alex["pid"])[0]["cbid"]
    kid = people.add_family(alex, "Mia")
    card = [p for p in slack.sent("chat.postMessage") if p.get("blocks")][-1]
    assert any("`dessert`" in json.dumps(b) for b in card["blocks"] if b["type"] == "context")
    buttons = {e["action_id"]: e for e in card["blocks"][-1]["elements"]}
    assert set(buttons) == {"open_recipe", "show_list", "rate", "feedback_hint", "grocery", "share_link", "cook_next"}
    rid = buttons["rate"]["value"]

    def act(action_id, value, response_url="https://hooks.slack.com/x"):
        run({"kind": "action", "team": TEAM, "channel": "D1", "user": "U1", "action_id": action_id, "value": value,
             "message_ts": "999.1", "thread_ts": "100.1", "response_url": response_url})

    act("rate", rid)
    picker = slack.sent("chat.postEphemeral")[-1]
    menus = [b["accessory"] for b in picker["blocks"] if b.get("accessory")]
    assert [b["text"]["text"] for b in picker["blocks"][1:]] == ["*You*", "*Mia*"]
    act(menus[1]["action_id"], f"{rid}|{kid['pid']}|awesome")
    assert [(c["name"], c["value"]) for c in recipes.get(alex, rid)["ratings"]] == [("Mia", "awesome")]
    reply = slack.sent("response_url")[-1]
    assert reply["replace_original"] and "Mia :star-struck: Awesome" in json.dumps(reply["blocks"])
    act(menus[1]["action_id"], f"{rid}|{kid['pid']}|")                   # Clear
    assert recipes.get(alex, rid)["ratings"] == []

    act("cook_next", buttons["cook_next"]["value"])
    assert "Added to Cook next" in slack.sent("chat.postEphemeral")[-1]["text"]
    run({"kind": "slash", "team": TEAM, "channel": "D1", "user": "U1", "text": "cooknext",
         "response_url": "https://hooks.slack.com/x"})
    assert "1. <" in json.dumps(slack.sent("response_url")[-1]["blocks"])
    act("cook_next", buttons["cook_next"]["value"])
    assert "Removed from Cook next" in slack.sent("chat.postEphemeral")[-1]["text"]
    run({"kind": "slash", "team": TEAM, "channel": "D1", "user": "U1", "text": "search espresso",
         "response_url": "https://hooks.slack.com/x"})
    assert f"/recipes/{rid}|" in json.dumps(slack.sent("response_url")[-1]["blocks"])
    from recipeagent.domain import search

    assert search.cook_next(alex, cbid) == []


def test_ingress_passes_select_menu_values_from_ephemeral_messages(slack):
    payload = {"type": "block_actions", "team": {"id": TEAM}, "user": {"id": "U1"},
               "container": {"type": "message", "message_ts": "7.7", "channel_id": "D1", "is_ephemeral": True,
                             "thread_ts": "5.5"},
               "response_url": "https://hooks.slack.com/y",
               "actions": [{"action_id": "rate_pick:p_1", "type": "static_select", "action_ts": "10",
                            "selected_option": {"value": "r_1|p_1|good"}}]}
    body = urllib.parse.urlencode({"payload": json.dumps(payload)})
    slack_ingress.handler(signed(body, "application/x-www-form-urlencoded"), None)
    sent = slack_ingress.SENT[-1]
    assert (sent["value"], sent["channel"], sent["thread_ts"]) == ("r_1|p_1|good", "D1", "5.5")


def test_thread_reply_is_feedback_and_buttons_accept_and_save_preference(slack, monkeypatch):
    from recipeagent.domain import preferences, variations
    from recipeagent.ingest import fetch

    page = "<html><body><pre>" + SOURCE + "</pre></body></html>"
    monkeypatch.setattr(fetch, "fetch", lambda url: fetch.Page(url, 200, "text/html", page.encode()))
    z = {"target": "", "step": "", "inputs": [], "qty": 0, "qty_max": 0, "unit": "", "item": "", "note": "",
         "amount": "stated", "aisle": "other", "action": "", "detail": "", "time_min": 0, "temp_f": 0}
    monkeypatch.setitem(llm.FAKE_ROLES, "variation", lambda *a: {
        "summary": "Less vanilla", "changes": [{**z, "op": "change_ingredient", "target": "i3", "qty": 0.125,
                                                "reason": "It was taking over."}],
        "preference": {"statement": "finds vanilla strong", "items": ["vanilla"]}})
    run(msg("<https://example.test/brownies>"))                 # card posted in thread 100.1
    alex = people.by_email("alex@example.test")
    rid = recipes.list_in(alex, cookbooks.list_for(alex["pid"])[0]["cbid"])[0]["rid"]

    # ingress: replies pass only in a thread that holds a recipe card
    reply = {"type": "message", "channel": "D1", "user": "U1", "ts": "101.1", "thread_ts": "100.1",
             "text": "way too much vanilla"}
    slack_ingress.handler(event(reply), None)
    slack_ingress.handler(event({**reply, "ts": "101.2", "thread_ts": "55.5"}), None)
    assert [(m["ts"], m.get("thread_ts")) for m in slack_ingress.SENT] == [("101.1", "100.1")]

    run(slack_ingress.SENT[0])
    posts = [p for p in slack.sent("chat.postMessage") if p.get("thread_ts") == "100.1"]
    proposal, ask = posts[-2], posts[-1]
    assert "1/4 tsp vanilla extract → 1/8 tsp" in json.dumps(proposal["blocks"], ensure_ascii=False)
    accept = next(e for e in proposal["blocks"][-1]["elements"] if e["action_id"] == "accept_variation")
    pref_me = next(e for e in ask["blocks"][-1]["elements"] if e["action_id"] == "pref_save:me")

    def act(action_id, value, user="U1"):
        run({"kind": "action", "team": TEAM, "channel": "D1", "user": user, "action_id": action_id, "value": value,
             "message_ts": "999.1", "thread_ts": "100.1", "response_url": "https://hooks.slack.com/x"})

    act("accept_variation", accept["value"])
    assert recipes.get(alex, rid)["meta"]["main"] == 2
    assert "version 2" in slack.sent("response_url")[-1]["text"]
    act("pref_save:me", pref_me["value"])
    assert [p["statement"] for p in preferences.list_for(alex)] == ["finds vanilla strong"]

    # someone else's reply in a shared channel goes to the owner (inbox + DM)
    cb = cookbooks.create(alex, "Family")["cbid"]
    recipes.add_to_cookbook(alex, rid, cb)
    cookbooks.share(alex, cb, "bo@example.test", "viewer")
    run({**msg("a bit dry in the middle", channel="D2", user="U2", ts="102.1"), "thread_ts": "100.1"})
    assert slack.sent("chat.postEphemeral") == []                  # D2 thread isn't a recipe thread: ignored
    from recipeagent.slack import links

    links.remember_thread(TEAM, "C9", "300.1", rid)
    run({**msg("a bit dry in the middle", channel="C9", user="U2", ts="301.1"), "thread_ts": "300.1"})
    assert "passed that on to U1" in slack.sent("chat.postEphemeral")[-1]["text"]
    dm = slack.sent("chat.postMessage")[-1]
    assert dm["channel"] == "U1" and "Draft a variation" in json.dumps(dm["blocks"])
    assert variations.unseen(alex) == 1


def test_log_this_bug_keeps_the_thread_and_skips_import(slack, monkeypatch):
    from recipeagent import apphub_feedback

    logged = []
    monkeypatch.setattr(api, "bot_user_id", lambda: "UBOT")
    monkeypatch.setattr(apphub_feedback, "log", lambda **kw: logged.append(kw) or "FB-ABCDEF")
    thread = [{"user": "U1", "text": "https://example.test/pie imported the wrong pie", "ts": "100.1"},
              {"user": "U1", "text": "<@UBOT> log this bug", "ts": "100.3",
               "files": [{"name": "s.png", "mimetype": "image/png", "url_private": "https://files.slack.com/s"}]}]
    real = slack.call
    slack.call = lambda method, payload: {"messages": thread} if method == "conversations.replies" else real(method, payload)
    run(msg("<@UBOT> log this bug", channel="C1", ts="100.3") | {"thread_ts": "100.1"})
    kw = logged[0]
    assert kw["app"] == "recipeagent" and kw["source"] == "slack" and kw["text"] == ""
    assert [m["ts"] for m in kw["context"]["messages"]] == ["100.1", "100.3"] and kw["context"]["thread_ts"] == "100.1"
    assert kw["files"][0][0] == "s.png" and kw["reporter"]["slack"] == "U1"
    assert any("FB-ABCDEF" in p["text"] for p in slack.sent("chat.postMessage"))
    assert not slack.sent("reactions.add")                       # no import started for the URL in the thread


def test_top_level_log_request_logs_only_that_message(slack, monkeypatch):
    from recipeagent import apphub_feedback

    logged = []
    monkeypatch.setattr(api, "bot_user_id", lambda: "UBOT")
    monkeypatch.setattr(apphub_feedback, "log", lambda **kw: logged.append(kw) or "FB-ABCDEF")
    real = slack.call
    slack.call = lambda method, payload: ({"messages": [{"user": "U1", "text": "<@UBOT> log a feature: meal plans", "ts": "100.1"},
                                                        {"user": "U2", "text": "yes!", "ts": "100.2"}]}
                                          if method == "conversations.replies" else real(method, payload))
    run(msg("<@UBOT> log a feature: meal plans", channel="C1"))
    assert logged[0]["text"] == "meal plans" and len(logged[0]["context"]["messages"]) == 1


def test_plain_mentions_are_not_feedback(slack, monkeypatch):
    from recipeagent import feedback_log

    monkeypatch.setattr(api, "bot_user_id", lambda: "UBOT")
    assert not feedback_log.wants_log("<@UBOT> log this")
    assert not feedback_log.wants_log("log this bug")              # not addressed to the bot
    assert feedback_log.wants_log("<@UBOT> log this bug: the timer resets")


def test_ingress_passes_log_requests_in_threads_without_recipes(slack, monkeypatch):
    monkeypatch.setattr(api, "bot_user_id", lambda: "UBOT")
    ev = {"type": "message", "user": "U1", "channel": "C1", "ts": "200.2", "thread_ts": "200.1"}
    slack_ingress.handler(event(ev | {"text": "just chatting"}), None)
    assert not slack_ingress.SENT
    slack_ingress.handler(event(ev | {"text": "<@UBOT> log this bug", "ts": "200.3"}), None)
    assert len(slack_ingress.SENT) == 1
