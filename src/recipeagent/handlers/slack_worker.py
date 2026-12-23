"""SQS FIFO → Slack work: top-level messages (imports), button clicks and /recipe commands.

Message rules (SPEC §3.1), in a DM with the bot or a channel linked to a cookbook:
  • files → one import (up to 10 photos are one recipe unless clearly separate; or one PDF; or one video)
  • links → one import per link (up to 3)
  • longer text (a pasted recipe) → a text import
  • a short DM → help. Short channel chatter is ignored.
The result is posted in the message's thread by the import worker (slack/notify.py).

A reply in a thread that holds a recipe card is **feedback** on that recipe ("too cinnamon forward"). The owner's
feedback starts a suggested variation, posted back in the thread with Accept / Edit / Discard; anyone else's is
passed to the owner (inbox + DM). Then the author may be asked whether it's a house preference.
"""

from __future__ import annotations

import json
import logging
import re
import uuid

from recipeagent import blobs, imports, usage
from recipeagent.domain import (
    grocery,
    ids,
    people,
    ratings,
    recipes,
    render,
    search,
    shares,
    tags,
    variations,
)
from recipeagent.domain.errors import DomainError, Forbidden
from recipeagent.ingest import media
from recipeagent.settings import get_settings
from recipeagent.slack import api, blocks, links

log = logging.getLogger()
log.setLevel(logging.INFO)
URL_RE = re.compile(r"<(https?://[^|>\s]+)(?:\|[^>]*)?>")
MENTION_RE = re.compile(r"<[@#!][^>]+>")
MAX_LINKS = 3


def help_text() -> str:
    return ("Send me a recipe and I'll add it to your cookbook in one format:\n"
            "• a link to a recipe site, Instagram, TikTok or YouTube post\n"
            "• photos of a recipe (several photos of one recipe in one message)\n"
            "• a PDF (a site that won't load? print it to PDF) or a video\n"
            "• or paste the recipe text\n"
            "In a channel, `/recipe link <cookbook>` sends that channel's recipes to a shared cookbook. "
            f"Everything is also at {get_settings().site_url}")


def _is_recipe_text(text: str) -> bool:
    lines = [x for x in text.splitlines() if x.strip()]
    return len(text) >= 300 or (len(lines) >= 4 and len(text) >= 120)


def _notify(m: dict) -> dict:
    return {"slack": {"team": m["team"], "channel": m["channel"], "ts": m["ts"]}}


def _start(person: dict, cbid: str, m: dict, **kw) -> None:
    out = imports.start(person, cbid, notify=_notify(m), **kw)
    if out["status"] == "duplicate":
        payload = json.dumps({"url": kw.get("url"), "cbid": cbid})
        api.post(m["channel"], "You already have this recipe.", thread_ts=m["ts"],
                 blocks=blocks.duplicate(out["existing"], payload))
        return
    api.react(m["channel"], m["ts"], "hourglass_flowing_sand")
    imports.dispatch(out["job"]["id"])


def _files(person: dict, m: dict) -> list[str]:
    """Copy Slack files we can read into uploads/<pid>/ and return their keys."""
    picked = [f for f in m["files"] if media.kind_of(f.get("mimetype") or "")]
    if not picked:
        raise DomainError("Those files aren't photos, a PDF or a video I can read.")
    media.plan([{"type": f["mimetype"], "size": int(f.get("size") or 0), "name": f.get("name")} for f in picked])
    keys = []
    for f in picked:
        ctype = f["mimetype"].lower()
        data = api.download(f, media.TYPES[ctype][2])
        real = media.sniff(data[:64])
        if not real:
            raise DomainError(f"{f.get('name') or 'A file'} isn't a photo, PDF or video I can read.")
        key = f"uploads/{person['pid']}/{uuid.uuid4().hex}.{media.TYPES[real][1]}"
        blobs.put(key, data, real)
        keys.append(key)
    return keys


def _feedback_for(person: dict, rid: str, text: str, m: dict) -> None:
    notify = {"slack": {"team": m["team"], "channel": m["channel"], "ts": m["thread_ts"], "msg": m["ts"]}}
    out = variations.leave_feedback(person, rid, text, notify=notify)
    meta = recipes.get(person, rid)["meta"]
    if out.get("proposal"):
        api.react(m["channel"], m["ts"], "hourglass_flowing_sand")
    elif out.get("draft_error"):
        api.ephemeral(m["channel"], m["user"], out["draft_error"], thread_ts=m["thread_ts"])
    else:
        owner = people.get(meta["owner"])
        api.react(m["channel"], m["ts"], "memo")
        api.ephemeral(m["channel"], m["user"], f"Thanks — I passed that on to {owner['name'] if owner else 'the owner'}, "
                      "who can turn it into a variation.", thread_ts=m["thread_ts"])


def on_reply(m: dict, person: dict, text: str) -> None:
    """A reply in a recipe card's thread: feedback on that recipe."""
    if len(text.split()) < 2:
        return                                         # "thanks", "👍": not feedback
    rids = [r for r in links.thread_recipes(m["team"], m["channel"], m["thread_ts"]) if recipes.role_for(person, r)]
    if not rids:
        return
    if len(rids) == 1:
        _feedback_for(person, rids[0], text, m)
        return
    text = text[:variations.MAX_FEEDBACK]
    buttons = [{"type": "button", "text": {"type": "plain_text", "text": recipes.get(person, r)["meta"]["title"][:70]},
                "action_id": f"feedback_for:{r}", "value": json.dumps({"rid": r, "text": text, "ts": m["ts"]})[:2000]}
               for r in rids[:5]]
    api.ephemeral(m["channel"], m["user"], "Which recipe is that about?", thread_ts=m["thread_ts"], blocks=[
        {"type": "section", "text": {"type": "mrkdwn", "text": "Which recipe is that feedback about?"}},
        {"type": "actions", "elements": buttons}])


def on_message(m: dict) -> None:
    team, channel, user = m["team"], m["channel"], m["user"]
    from recipeagent import feedback_log

    if feedback_log.from_slack(m):          # "@recipes log this bug …" → App Hub feedback
        return
    if m.get("thread_ts"):
        person = links.person_for(team, user)
        if person:
            try:
                on_reply(m, person, MENTION_RE.sub(" ", m["text"]).strip())
            except (Forbidden, usage.LimitReached) as e:
                api.ephemeral(channel, user, str(e), thread_ts=m["thread_ts"])
            except DomainError as e:
                api.post(channel, str(e), thread_ts=m["thread_ts"])
        return
    is_dm = channel.startswith("D")
    text = MENTION_RE.sub(" ", m["text"]).strip()
    urls = URL_RE.findall(m["text"])
    wants_import = bool(m["files"]) or bool(urls) or _is_recipe_text(text)
    if not wants_import:
        if is_dm:
            api.post(channel, help_text())
        return
    person = links.person_for(team, user)
    if not person:
        api.ephemeral(channel, user, "I couldn't find an email on your Slack profile, so I can't match you to a "
                      "recipes account.")
        return
    cbid = links.cookbook_for(team, channel, person)
    if not cbid:
        _hint_unlinked(team, channel)
        return
    try:
        if m["files"]:
            _start(person, cbid, m, uploads=_files(person, m))
        elif urls:
            for u in urls[:MAX_LINKS]:
                _start(person, cbid, m, url=u)
        else:
            _start(person, cbid, m, text=text)
    except (Forbidden, usage.LimitReached) as e:
        api.ephemeral(channel, user, str(e), thread_ts=m["ts"])
    except DomainError as e:
        api.post(channel, str(e), thread_ts=m["ts"])


def _hint_unlinked(team: str, channel: str) -> None:
    from recipeagent import db

    try:
        db.data().put_new({"pk": f"SLACKCH#{team}#{channel}", "sk": "HINTED", "at": ids.now()})
    except db.Conflict:
        return
    api.post(channel, "This channel isn't linked to a cookbook yet, so I'm not importing here. "
             "Run `/recipe link <cookbook name>` to send this channel's recipes to one of your cookbooks.")


def on_action(m: dict) -> None:
    person = links.person_for(m["team"], m["user"])
    if not person:
        return
    try:
        if m["action_id"] == "show_list":
            r = recipes.get(person, m["value"])
            view = render.view(r["doc"])
            for part in blocks.chunks(blocks.ingredients_text(view) + "\n\n" + blocks.method_text(view)):
                api.post(m["channel"], part, thread_ts=m["thread_ts"],
                         blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": part}}])
        elif m["action_id"] == "rate":
            r = recipes.get(person, m["value"])
            current = {c["pid"]: c["value"] for c in r["ratings"]}
            api.ephemeral(m["channel"], m["user"], f"Rate {r['meta']['title']}", thread_ts=m["thread_ts"],
                          blocks=blocks.rate_picker(m["value"], r["meta"]["title"], r["raters"], current))
        elif m["action_id"].startswith("rate_pick:"):
            rid, pid, value = (m["value"] or "||").split("|", 2)
            ratings.rate(person, rid, pid, value or None)
            r = recipes.get(person, rid)
            current = {c["pid"]: c["value"] for c in r["ratings"]}
            if m.get("response_url"):
                api.respond(m["response_url"], "Saved.", replace=True, blocks=[
                    *blocks.rate_picker(rid, r["meta"]["title"], r["raters"], current),
                    {"type": "context", "elements": [{"type": "mrkdwn", "text": ":white_check_mark: Saved. "
                                                      + (blocks.ratings_line(r["ratings"]) or "No ratings yet.")}]}])
        elif m["action_id"] == "cook_next":
            p = json.loads(m["value"] or "{}")
            r = recipes.get(person, p["rid"])
            entry = next((c for c in r["cookbooks"] if c["cbid"] == p["cbid"]), None)
            if not entry:
                raise Forbidden("That recipe isn't in a cookbook you can see.")
            on = not entry["cook_next"]
            tags.set_cook_next(person, p["cbid"], p["rid"], on)
            api.ephemeral(m["channel"], m["user"], (f":pushpin: Added to Cook next in “{entry['name']}”." if on else
                                                    f"Removed from Cook next in “{entry['name']}”."),
                          thread_ts=m["thread_ts"])
        elif m["action_id"] == "grocery":
            r = recipes.get(person, m["value"])
            api.post(m["channel"], f"Grocery list — {r['meta']['title']}", thread_ts=m["thread_ts"],
                     blocks=blocks.grocery_list(m["value"], r["meta"]["title"], grocery.build(r["doc"])))
        elif m["action_id"] == "share_link":
            s = shares.create(person, m["value"])
            api.ephemeral(m["channel"], m["user"], f"Anyone with this link can see the recipe (no ratings or names): "
                          f"{get_settings().site_url}{s['path']}\nRevoke it on the recipe page any time.",
                          thread_ts=m["thread_ts"])
        elif m["action_id"] == "feedback_hint":
            api.ephemeral(m["channel"], m["user"], "Reply in this thread with what you'd change — “too sweet”, "
                          "“needed 10 more minutes” — and I'll suggest a variation.", thread_ts=m["thread_ts"])
        elif m["action_id"].startswith("feedback_for:"):
            p = json.loads(m["value"] or "{}")
            _feedback_for(person, p["rid"], p["text"], {**m, "ts": p.get("ts") or m["message_ts"]})
            if m.get("response_url"):
                api.respond(m["response_url"], "Got it.", replace=True)
        elif m["action_id"] == "draft_variation":
            p = json.loads(m["value"] or "{}")
            variations.start_draft(person, p["rid"], fbid=p["fbid"], notify={"slack": {
                "team": m["team"], "channel": m["channel"], "ts": m["thread_ts"]}})
            api.post(m["channel"], ":hourglass_flowing_sand: Working on a variation…", thread_ts=m["thread_ts"])
        elif m["action_id"] in ("accept_variation", "discard_variation"):
            p = json.loads(m["value"] or "{}")
            title = recipes.get(person, p["rid"])["meta"]["title"]
            if m["action_id"] == "accept_variation":
                out = variations.accept(person, p["rid"], p["propid"])
                text = (f":white_check_mark: Accepted — version {out['n']} of <{blocks.recipe_url(p['rid'])}|"
                        f"{blocks.esc(title)}> is now the main version.")
            else:
                variations.discard(person, p["rid"], p["propid"])
                text = "Discarded. Your feedback is still saved with the recipe."
            if m.get("response_url"):
                api.respond(m["response_url"], text, ephemeral_=False, replace=True,
                            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}])
        elif m["action_id"].startswith("pref_save:"):
            p = json.loads(m["value"] or "{}")
            saved = variations.answer_preference(person, p["rid"], p["fbid"], p["scope"])
            text = (f":house: Saved “{blocks.esc(saved['statement'])}” for "
                    f"{'the household' if saved['who'] == 'Household' else blocks.esc(saved['who'])}. "
                    "I'll suggest changes when a recipe runs into it." if saved else "OK — not saved.")
            if m.get("response_url"):
                api.respond(m["response_url"], text, ephemeral_=False, replace=True,
                            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}])
        elif m["action_id"] == "import_anyway":
            p = json.loads(m["value"] or "{}")
            msg = {"team": m["team"], "channel": m["channel"], "ts": m["thread_ts"]}
            out = imports.start(person, p["cbid"], url=p["url"], force=True, notify=_notify(msg))
            api.react(m["channel"], m["thread_ts"], "hourglass_flowing_sand")
            imports.dispatch(out["job"]["id"])
    except DomainError as e:
        api.ephemeral(m["channel"], m["user"], str(e), thread_ts=m["thread_ts"])


def on_slash(m: dict) -> None:
    words = m["text"].strip().split(maxsplit=1)
    cmd, arg = (words[0].lower() if words else "help"), (words[1] if len(words) > 1 else "")
    person = links.person_for(m["team"], m["user"])

    def say(text: str) -> None:
        api.respond(m["response_url"], text)

    if not person:
        say("I couldn't find an email on your Slack profile, so I can't match you to a recipes account.")
        return
    try:
        if cmd == "link":
            if not arg:
                say("Usage: `/recipe link <cookbook name>`")
                return
            cb = links.link(m["team"], m["channel"], person, arg)
            api.post(m["channel"], f"Recipes posted in this channel now go to the cookbook “{cb['name']}”. "
                     "Post a link, photos, a PDF or a video — or paste a recipe.")
            say(f"Linked to “{cb['name']}”.")
        elif cmd == "unlink":
            name = links.unlink(m["team"], m["channel"], person)
            say(f"Unlinked from “{name}”." if name else "This channel isn't linked to a cookbook.")
        elif cmd in ("search", "find"):
            if not arg:
                say("Usage: `/recipe search <words>` — e.g. `/recipe search chicken thighs`")
                return
            rows = search.search(person, {"q": arg})
            api.respond(m["response_url"], f"Recipes matching “{arg}”",
                        blocks=blocks.recipe_list(f"Recipes matching “{arg}”", rows))
        elif cmd in ("cooknext", "next"):
            cbid = links.cookbook_for(m["team"], m["channel"], person)
            if not cbid:
                say("This channel isn't linked to a cookbook. Try it in a DM with me, or `/recipe link <cookbook>`.")
                return
            from recipeagent.domain import cookbooks

            name = cookbooks.get(cbid)["name"]
            api.respond(m["response_url"], f"Cook next in {name}",
                        blocks=blocks.recipe_list(f"Cook next in “{name}”", search.cook_next(person, cbid), numbered=True))
        elif cmd == "status":
            if m["channel"].startswith("D"):
                where = "Recipes you send here go to your “My recipes”."
            elif cbid := links.linked(m["team"], m["channel"]):
                from recipeagent.domain import cookbooks

                where = f"This channel is linked to “{cookbooks.get(cbid)['name']}”."
            else:
                where = "This channel isn't linked to a cookbook."
            u = usage.today(person["pid"])
            say(f"{where}\nYou're signed in as {person['email']}. Imports today: {u['imports']} of {u['imports_limit']}.")
        else:
            say(help_text() + "\n\nCommands: `/recipe search <words>` · `/recipe cooknext` · `/recipe link <cookbook>` · "
                "`/recipe unlink` · `/recipe status` · `/recipe help`")
    except DomainError as e:
        say(str(e))


HANDLERS = {"message": on_message, "action": on_action, "slash": on_slash}


def handler(event, _context):
    failures = []
    for rec in event.get("Records", []):
        m = json.loads(rec["body"])
        try:
            if m["kind"] == "message":
                from recipeagent import apphub_usage

                apphub_usage.event(app="recipeagent", action="slack_message", slack_user=m.get("user"),
                                   slack_team=m.get("team"))
            HANDLERS[m["kind"]](m)
        except api.SlackError as e:
            log.warning(json.dumps({"event": "slack_error", "kind": m["kind"], "code": e.code}))
        except Exception:
            log.exception("slack work failed")
            failures.append({"itemIdentifier": rec["messageId"]})
        log.info(json.dumps({"event": "slack_work", "kind": m["kind"]}))
    return {"batchItemFailures": failures}

