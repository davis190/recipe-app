"""Bugs and ideas → App Hub (apphub_feedback.py: this account's apphub-feedback table + bucket, made by App Hub's
StackSet). Slack: "@recipes log this bug …" / "… log a feature …" — in a thread the whole thread is kept (messages +
files), otherwise just that message; caught before imports and recipe feedback. Web: the footer's "Report a problem
or idea" (POST /api/feedback). Logs carry the item id only.
"""

from __future__ import annotations

import base64
import json
import logging

from recipeagent import apphub_feedback
from recipeagent.slack import api, links

log = logging.getLogger(__name__)
APP = "recipeagent"
MAX_BODY = 5_800_000           # the footer's screenshot (Lambda's request limit is 6 MB)


def wants_log(text: str) -> bool:
    bot = api.bot_user_id()
    return bool(bot) and f"<@{bot}>" in (text or "") and apphub_feedback.is_log_request(text)


def from_slack(m: dict) -> str | None:
    """Handle "@recipes log this bug …" if that's what `m` is. Returns the item id, or None if it isn't one."""
    if not wants_log(m.get("text") or ""):
        return None
    team, channel, user, ts, root = m["team"], m["channel"], m["user"], m["ts"], m.get("thread_ts")
    reply_to = root or ts
    try:
        try:
            got = api.call_form("conversations.replies", channel=channel, ts=root or ts, limit=100)
            messages = got.get("messages") or []
            if not root:
                messages = messages[:1]
        except Exception as e:             # history unreadable: keep at least this message
            log.warning(json.dumps({"event": "feedback_history_failed", "error": type(e).__name__}))
            messages = [{"user": user, "text": m.get("text") or "", "ts": ts, "files": m.get("files") or []}]
        ctx, files = apphub_feedback.slack_context(None, channel, ts=ts, thread_ts=root, messages=messages,
                                                   download=lambda f: api.download(f, apphub_feedback.MAX_FILE_BYTES))
        person = links.person_for(team, user)
        reporter = {"slack": user, "slack_team": team, **({"email": person["email"]} if person and person.get("email") else {})}
        fid = apphub_feedback.log(app=APP, text=apphub_feedback.request_text(m.get("text") or ""), source="slack",
                                  reporter=reporter, context=ctx, files=files)
    except Exception:
        log.exception("feedback log failed")
        api.post(channel, ":warning: I couldn't log that just now — try again in a minute.", thread_ts=reply_to)
        return "error"
    log.info(json.dumps({"event": "feedback_logged", "id": fid, "messages": len(ctx["messages"]), "files": len(files)}))
    api.post(channel, f":memo: Logged {'this thread' if root else 'that'} as *{fid}* — it's on the list of bugs and "
             "ideas to work through.", thread_ts=reply_to)
    return fid


def from_web(person: dict, event: dict) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    if len(raw) > MAX_BODY:
        raise ValueError("That screenshot is too big (4 MB at most).")
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("Bad request.") from None
    fid = apphub_feedback.web_submit(app=APP, body=body if isinstance(body, dict) else {}, email=person.get("email"))
    log.info(json.dumps({"event": "feedback_logged", "id": fid, "via": "web"}))
    return {"id": fid}
