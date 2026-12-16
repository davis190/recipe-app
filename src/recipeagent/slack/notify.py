"""Slack output from background work: an import's result in the thread it came from (a recipe card per recipe,
with the table as an image, or the reason it failed; ⏳ → ✅ / ❌ on the original message), suggested variations
in the thread the feedback came from, and a DM to a recipe's owner when someone else leaves feedback."""

from __future__ import annotations

import json
import logging

from recipeagent import db
from recipeagent.domain import people, recipes, render
from recipeagent.slack import api, blocks, links
from recipeagent.slack import render as png

log = logging.getLogger()


def post_card(channel: str, thread_ts: str | None, viewer: dict, rid: str, cbid: str | None = None, *,
              team: str | None = None) -> None:
    r = recipes.get(viewer, rid)
    entry = next((c for c in r["cookbooks"] if c["cbid"] == cbid), None)
    view = render.view(r["doc"])
    file_id = None
    if view["table"]["prefer"] == "table" and (data := png.png(view)):
        try:
            file_id = api.upload_image(data, f"{rid}.png", f"{view['title']} as a table")
        except api.SlackError as e:
            log.info(json.dumps({"event": "table_upload_failed", "code": e.code}))
    api.post(channel, view["title"], thread_ts=thread_ts, blocks=blocks.card(
        rid, r["meta"], view, file_id, cbid=cbid if entry else None, tags=(entry or {}).get("tags"),
        cook_next=bool(entry and entry["cook_next"]), similar=r["similar"], house=r["house"]))
    if team and thread_ts:
        links.remember_thread(team, channel, thread_ts, rid)


def import_finished(job: dict) -> None:
    s = job["notify"]["slack"]
    channel, ts = s["channel"], s["ts"]
    api.react(channel, ts, "hourglass_flowing_sand", remove=True)
    if job["status"] != "done":
        api.react(channel, ts, "x")
        api.post(channel, job.get("error") or "I couldn't import that.", thread_ts=ts)
        return
    viewer = people.get(job["pid"])
    for r in job.get("recipes") or []:
        post_card(channel, ts, viewer, r["rid"], job["cbid"], team=s.get("team"))
    api.react(channel, ts, "white_check_mark")


def feedback_left(meta: dict, fb: dict, author: dict) -> None:
    """DM the owner (if they use Slack) that someone else left feedback, with a Draft button."""
    if not (who := links.slack_user(meta["owner"])):
        return
    _, user = who
    api.post(user, f"{author['name']} left feedback on {meta['title']}",
             blocks=blocks.feedback_dm(meta["rid"], meta["title"], author["name"], fb["text"], fb["fbid"]))


def proposal_ready(p: dict) -> None:
    s = p["notify"]["slack"]
    channel, ts = s["channel"], s["ts"]
    if s.get("msg"):
        api.react(channel, s["msg"], "hourglass_flowing_sand", remove=True)
    m = db.data().get(f"RECIPE#{p['rid']}", "META") or {}
    from recipeagent.domain import variations

    api.post(channel, "Suggested variation", thread_ts=ts,
             blocks=blocks.proposal(p["rid"], m.get("title", "this recipe"), variations.public(p)))
    f = db.data().get(f"RECIPE#{p['rid']}", f"FB#{p['fbid']}") if p.get("fbid") else None
    if f and f.get("pref_status") == "asked" and (author := people.get(f["by"])):
        others = [x for x in people.household_members(author["household"]) if x["pid"] != author["pid"]]
        api.post(channel, "Save as a house preference?", thread_ts=ts,
                 blocks=blocks.preference_ask(p["rid"], f["fbid"], f["pref"]["statement"],
                                              [{"pid": o["pid"], "name": o["name"]} for o in others]))
