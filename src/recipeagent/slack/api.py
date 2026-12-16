"""Minimal Slack Web API client (bot token from SSM, stdlib HTTP). Honors 429 Retry-After.

Tests set `FAKE` to an object with `call(method, payload) -> dict` and `download(url) -> bytes`.
"""

from __future__ import annotations

import functools
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from recipeagent.secrets import get_secret

log = logging.getLogger()
FAKE = None
API = "https://slack.com/api/"


class SlackError(RuntimeError):
    def __init__(self, msg: str, code: str | None = None):
        super().__init__(msg)
        self.code = code


def _send(method: str, data: bytes, content_type: str, attempts: int = 3) -> dict:
    token = get_secret("slack/bot_token")
    for i in range(attempts):
        req = urllib.request.Request(API + method, data=data, method="POST",  # noqa: S310 — fixed https URL
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
                body = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < attempts - 1:
                time.sleep(min(int(e.headers.get("Retry-After", "1")), 20))
                continue
            raise SlackError(f"{method}: HTTP {e.code}", "http_error") from None
        if not body.get("ok"):
            raise SlackError(f"{method}: {body.get('error')}", body.get("error"))
        return body
    raise SlackError(f"{method}: rate limited", "ratelimited")


def call(method: str, **payload) -> dict:
    if FAKE is not None:
        return FAKE.call(method, payload)
    return _send(method, json.dumps(payload).encode(), "application/json; charset=utf-8")


def call_form(method: str, **params) -> dict:
    """Methods that only take form/query arguments (users.info, files.getUploadURLExternal)."""
    if FAKE is not None:
        return FAKE.call(method, params)
    return _send(method, urllib.parse.urlencode(params).encode(), "application/x-www-form-urlencoded")


@functools.cache
def bot_user_id() -> str:
    return call("auth.test").get("user_id", "")


def post(channel: str, text: str, *, thread_ts: str | None = None, blocks: list | None = None) -> dict:
    payload = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    if blocks:
        payload["blocks"] = blocks
    return call("chat.postMessage", **payload)


def ephemeral(channel: str, user: str, text: str, thread_ts: str | None = None, blocks: list | None = None) -> None:
    payload = {"channel": channel, "user": user, "text": text}
    if thread_ts:
        payload["thread_ts"] = thread_ts
    if blocks:
        payload["blocks"] = blocks
    call("chat.postEphemeral", **payload)


def react(channel: str, ts: str, name: str, *, remove: bool = False) -> None:
    try:
        call("reactions.remove" if remove else "reactions.add", channel=channel, timestamp=ts, name=name)
    except SlackError as e:
        if e.code not in ("already_reacted", "no_reaction", "message_not_found"):
            log.info(json.dumps({"event": "reaction_failed", "code": e.code}))


def respond(response_url: str, text: str, *, ephemeral_: bool = True, blocks: list | None = None,
            replace: bool = False) -> None:
    """Reply to a slash command or button via its response_url (only hooks.slack.com)."""
    if not response_url.startswith("https://hooks.slack.com/"):
        raise SlackError("bad response_url", "bad_response_url")
    if FAKE is not None:
        FAKE.call("response_url", {"text": text, "blocks": blocks, "replace_original": replace})
        return
    msg = {"response_type": "ephemeral" if ephemeral_ else "in_channel", "text": text, "replace_original": replace}
    if blocks:
        msg["blocks"] = blocks
    body = json.dumps(msg).encode()
    req = urllib.request.Request(response_url, data=body, method="POST",  # noqa: S310 — checked above
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=10).read()  # noqa: S310


def user_email(user: str) -> tuple[str | None, str | None]:
    """(verified workspace email, display name) for a Slack user. Bots and guests without email → (None, …)."""
    info = call_form("users.info", user=user).get("user") or {}
    if info.get("is_bot") or info.get("deleted"):
        return None, None
    prof = info.get("profile") or {}
    return (prof.get("email") or None), (prof.get("real_name") or info.get("real_name") or info.get("name"))


def download(file: dict, max_bytes: int) -> bytes:
    """A Slack-hosted file via bearer token. Only files.slack.com URLs — never send the token elsewhere."""
    url = file.get("url_private_download") or file.get("url_private") or ""
    if not url.startswith("https://files.slack.com/"):
        raise SlackError("file is not hosted by Slack", "bad_file_url")
    if (file.get("size") or 0) > max_bytes:
        raise SlackError(f"{file.get('name')}: too large", "too_large")
    if FAKE is not None:
        return FAKE.download(url)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {get_secret('slack/bot_token')}"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 — files.slack.com only
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise SlackError(f"{file.get('name')}: too large", "too_large")
    return data


def upload_image(data: bytes, filename: str, alt: str) -> str:
    """Upload a PNG privately (not shared to a channel) and return its file id for an image block."""
    slot = call_form("files.getUploadURLExternal", filename=filename, length=str(len(data)), alt_text=alt)
    if FAKE is None:
        if not slot["upload_url"].startswith("https://files.slack.com/"):
            raise SlackError("unexpected upload url", "bad_upload_url")
        req = urllib.request.Request(slot["upload_url"], data=data, method="POST",  # noqa: S310 — checked above
                                     headers={"Content-Type": "application/octet-stream"})
        urllib.request.urlopen(req, timeout=30).read()  # noqa: S310
    done = call("files.completeUploadExternal", files=[{"id": slot["file_id"], "title": alt}])
    return done["files"][0]["id"]
