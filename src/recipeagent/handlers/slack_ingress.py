"""API Gateway → Lambda: Slack Events API, interactivity (buttons) and the /recipe slash command.

Within Slack's 3-second window: verify the HMAC on the raw body and the workspace, keep only what the worker
acts on (top-level human messages, replies in a thread that holds a recipe card — feedback —, button clicks,
/recipe), claim the event in DynamoDB (duplicates and Slack's
retries collapse on it), then enqueue to SQS FIFO (group = channel). Acknowledge only after the queue accepted
the work; if enqueueing fails, release the claim and return 500 so Slack retries. Logs never contain text.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import json
import logging
import os
import time
import urllib.parse

from recipeagent import db
from recipeagent.secrets import get_optional, get_secret
from recipeagent.slack.verify import verify_signature

log = logging.getLogger()
log.setLevel(logging.INFO)
FILE_FIELDS = ("id", "name", "mimetype", "size", "url_private_download", "url_private")
SENT = []   # tests: messages that would have been enqueued


@functools.cache
def _sqs():
    import boto3

    return boto3.client("sqs")


def _resp(status: int, body: dict | str = "") -> dict:
    if isinstance(body, dict):
        return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}
    return {"statusCode": status, "body": body}


def _claim(key: str) -> bool:
    try:
        db.events().put_new({"pk": f"SLACK#{key}", "sk": "-", "ttl": int(time.time()) + 7 * 86400})
        return True
    except db.Conflict:
        return False


def _enqueue(msg: dict, group: str, key: str) -> dict:
    if not _claim(key):
        log.info(json.dumps({"event": "duplicate", "kind": msg["kind"]}))
        return _resp(200)
    try:
        if os.environ.get("SLACK_QUEUE_URL"):
            _sqs().send_message(QueueUrl=os.environ["SLACK_QUEUE_URL"], MessageBody=json.dumps(msg),
                                MessageGroupId=group, MessageDeduplicationId=hashlib.sha256(key.encode()).hexdigest())
        else:
            SENT.append(msg)
    except Exception:
        log.exception("enqueue failed")
        db.events().delete(f"SLACK#{key}", "-")
        return _resp(500, "retry")
    log.info(json.dumps({"event": "queued", "kind": msg["kind"]}))
    return _resp(200)


def handle_event(payload: dict) -> dict:
    ev = payload.get("event") or {}
    team = payload.get("team_id")
    if ev.get("type") != "message" or ev.get("bot_id") or ev.get("subtype") not in (None, "file_share"):
        return _resp(200)
    if not ev.get("user"):
        return _resp(200)
    reply = bool(ev.get("thread_ts")) and ev.get("thread_ts") != ev.get("ts")
    if reply:
        from recipeagent import feedback_log
        from recipeagent.slack import links

        if not links.thread_recipes(team, ev.get("channel"), ev["thread_ts"]) \
                and not feedback_log.wants_log(ev.get("text") or ""):
            return _resp(200)      # replies elsewhere are conversation, not for the bot ("@recipes log this bug" is)
    files = [{k: f.get(k) for k in FILE_FIELDS} for f in ev.get("files") or []]
    msg = {"kind": "message", "team": team, "channel": ev.get("channel"), "user": ev["user"], "ts": ev.get("ts"),
           "text": ev.get("text") or "", "files": files}
    if reply:
        msg["thread_ts"] = ev["thread_ts"]
    return _enqueue(msg, f"{team}:{ev.get('channel')}", f"{team}:{ev.get('channel')}:{ev.get('ts')}")


def handle_interaction(payload: dict, team_id: str) -> dict:
    if payload.get("type") != "block_actions":
        return _resp(200)
    team = (payload.get("team") or {}).get("id") or (payload.get("user") or {}).get("team_id")
    if team != team_id:
        return _resp(200)
    container = payload.get("container") or {}
    channel = (payload.get("channel") or {}).get("id") or container.get("channel_id")
    message = payload.get("message") or {}            # absent for ephemeral messages: fall back to the container
    msg_ts = message.get("ts") or container.get("message_ts")
    thread_ts = message.get("thread_ts") or container.get("thread_ts") or msg_ts
    for a in payload.get("actions") or []:
        if a.get("action_id") == "open_recipe":          # a link button: nothing to do
            continue
        value = a.get("value") if "value" in a else (a.get("selected_option") or {}).get("value")
        msg = {"kind": "action", "team": team, "channel": channel, "user": (payload.get("user") or {}).get("id"),
               "action_id": a.get("action_id"), "value": value, "message_ts": msg_ts, "thread_ts": thread_ts,
               "response_url": payload.get("response_url")}
        out = _enqueue(msg, f"{team}:{channel}", f"action:{a.get('action_ts')}:{a.get('action_id')}")
        if out["statusCode"] != 200:
            return out
    return _resp(200)


def handle_slash(form: dict, team_id: str) -> dict:
    if form.get("team_id") != team_id:
        return _resp(200, {"response_type": "ephemeral", "text": "This app belongs to another workspace."})
    msg = {"kind": "slash", "team": form["team_id"], "channel": form.get("channel_id"), "user": form.get("user_id"),
           "text": form.get("text", ""), "response_url": form.get("response_url")}
    out = _enqueue(msg, f"{form['team_id']}:slash", f"slash:{form.get('trigger_id')}")
    return out if out["statusCode"] != 200 else _resp(200, "")


def handler(event, _context):
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    if not verify_signature(get_secret("slack/signing_secret"), headers.get("x-slack-request-timestamp"),
                            body, headers.get("x-slack-signature")):
        log.warning("bad slack signature")
        return _resp(401, "invalid signature")
    is_json = headers.get("content-type", "").startswith("application/json")
    payload = json.loads(body) if is_json else None
    if payload and payload.get("type") == "url_verification":
        return _resp(200, {"challenge": payload["challenge"]})
    team_id = get_optional("slack/team_id")
    if not team_id:                       # setup not finished: scripts/slack_setup.py saves it
        log.warning("slack/team_id not set; ignoring")
        return _resp(200)
    if is_json:
        if payload.get("type") == "event_callback" and payload.get("team_id") == team_id:
            return handle_event(payload)
        return _resp(200)
    form = dict(urllib.parse.parse_qsl(body))
    if "payload" in form:
        return handle_interaction(json.loads(form["payload"]), team_id)
    if "command" in form:
        return handle_slash(form, team_id)
    return _resp(400, "unsupported request")
