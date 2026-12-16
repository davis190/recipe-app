"""Post an import's result back into the Slack thread it came from: a recipe card per recipe (with the table
as an image), or the reason it failed. Reactions on the original message show progress (⏳ → ✅ / ❌)."""

from __future__ import annotations

import json
import logging

from recipeagent.domain import people, recipes, render
from recipeagent.slack import api, blocks
from recipeagent.slack import render as png

log = logging.getLogger()


def post_card(channel: str, thread_ts: str | None, viewer: dict, rid: str, cbid: str | None = None) -> None:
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
        cook_next=bool(entry and entry["cook_next"]), similar=r["similar"]))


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
        post_card(channel, ts, viewer, r["rid"], job["cbid"])
    api.react(channel, ts, "white_check_mark")
