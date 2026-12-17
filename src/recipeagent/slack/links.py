"""Slack ↔ recipe accounts and channels ↔ cookbooks.

- A Slack user is the person with the same (workspace-verified) email. Someone who has never signed in on the
  web gets an account on first use, exactly like a first Google sign-in (people.sign_in), with a Slack login key.
- A channel is linked to one cookbook (`/recipe link <cookbook>`, editors only). DMs with the bot go to the
  person's private "My recipes". Unlinked channels are ignored apart from a one-time hint.

Items (data table):
  SLACKUSER#<team>#<user>   PERSON    pid (cache; re-resolved when the person is gone)
  SLACKCH#<team>#<channel>  LINK      cbid, by, at
  PERSON#<pid>              SLACKUSER#<team>    user (reverse: DM the person, e.g. feedback on their recipe)
  SLACKTHREAD#<team>#<channel>#<thread ts>  RECIPE#<rid>   a recipe card was posted in this thread (replies = feedback)
"""

from __future__ import annotations

import logging

from recipeagent import db
from recipeagent.domain import cookbooks, ids, people
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.slack import api

log = logging.getLogger()


def _person_for(team: str, user: str) -> dict | None:
    t = db.data()
    if (row := t.get(f"SLACKUSER#{team}#{user}", "PERSON")) and (p := people.get(row["pid"])):
        if not t.get(f"PERSON#{p['pid']}", f"SLACKUSER#{team}"):
            t.put({"pk": f"PERSON#{p['pid']}", "sk": f"SLACKUSER#{team}", "user": user})
        return p
    email, name = api.user_email(user)
    if not email:
        return None
    p = people.sign_in(f"slack:{team}:{user}", email, name)
    t.put({"pk": f"SLACKUSER#{team}#{user}", "sk": "PERSON", "pid": p["pid"], "at": ids.now()})
    t.put({"pk": f"PERSON#{p['pid']}", "sk": f"SLACKUSER#{team}", "user": user})
    return p


def slack_user(pid: str) -> tuple[str, str] | None:
    """(team, user) for a person who uses Slack, or None."""
    rows = db.data().query(f"PERSON#{pid}", "SLACKUSER#")
    return (rows[0]["sk"].split("#", 1)[1], rows[0]["user"]) if rows else None


def remember_thread(team: str, channel: str, thread_ts: str, rid: str) -> None:
    db.data().put({"pk": f"SLACKTHREAD#{team}#{channel}#{thread_ts}", "sk": f"RECIPE#{rid}", "rid": rid,
                   "at": ids.now()})


def thread_recipes(team: str, channel: str, thread_ts: str) -> list[str]:
    return [r["rid"] for r in db.data().query(f"SLACKTHREAD#{team}#{channel}#{thread_ts}", "RECIPE#")]


def linked(team: str, channel: str) -> str | None:
    row = db.data().get(f"SLACKCH#{team}#{channel}", "LINK")
    return row["cbid"] if row and cookbooks.get(row["cbid"]) else None


def cookbook_for(team: str, channel: str, person: dict) -> str | None:
    """Where an import from this channel goes: the linked cookbook, or the person's own in a DM."""
    if channel.startswith("D"):
        return next((c["cbid"] for c in cookbooks.list_for(person["pid"]) if c["default"] and c["role"] == "owner"),
                    None)
    return linked(team, channel)


def find_cookbook(person: dict, name: str) -> dict:
    name = " ".join(name.split()).lower()
    mine = cookbooks.list_for(person["pid"])
    hits = [c for c in mine if c["name"].lower() == name] or [c for c in mine if c["name"].lower().startswith(name)]
    if not hits:
        names = ", ".join(f"“{c['name']}”" for c in mine) or "none yet"
        raise NotFound(f"No cookbook called “{name}”. Yours: {names}.")
    if len(hits) > 1:
        raise Invalid("More than one cookbook matches — use the full name.")
    return hits[0]


def link(team: str, channel: str, person: dict, name: str) -> dict:
    if channel.startswith("D"):
        raise Invalid("Direct messages always go to your “My recipes”. Link a channel instead.")
    cb = find_cookbook(person, name)
    if cb["role"] == "viewer":
        raise Forbidden(f"You can only view “{cb['name']}”. Ask its owner to make you an editor.")
    db.data().put({"pk": f"SLACKCH#{team}#{channel}", "sk": "LINK", "cbid": cb["cbid"], "by": person["pid"],
                   "at": ids.now()})
    return cb


def unlink(team: str, channel: str, person: dict) -> str | None:
    cbid = linked(team, channel)
    if not cbid:
        return None
    role = cookbooks.role_of(cbid, person["pid"])
    if role not in ("owner", "editor"):
        raise Forbidden("Only the cookbook's editors can unlink this channel.")
    db.data().delete(f"SLACKCH#{team}#{channel}", "LINK")
    return cookbooks.get(cbid)["name"]


def person_for(team: str, user: str) -> dict | None:
    """The person for a Slack user (see _person_for), marked active today for the daily report."""
    p = _person_for(team, user)
    if p:
        try:
            from recipeagent import usage

            usage.seen(p["pid"], "slack")
        except Exception:                   # the activity mark never fails a Slack action
            log.warning("seen_failed")
    return p
