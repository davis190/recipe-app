"""SNS → Slack: AWS Budgets notifications, CloudWatch alarms and eval results land in the ops channel
(SSM slack/ops_channel). Until that's set, notifications are only logged."""

from __future__ import annotations

import json
import logging

from recipeagent.secrets import get_optional
from recipeagent.slack import api

log = logging.getLogger()
log.setLevel(logging.INFO)


def format_message(subject: str | None, message: str) -> str:
    try:
        alarm = json.loads(message)
    except (json.JSONDecodeError, TypeError):
        alarm = None
    if isinstance(alarm, dict) and "AlarmName" in alarm:
        state = alarm.get("NewStateValue", "?")
        icon = ":white_check_mark:" if state == "OK" else ":rotating_light:"
        return (f"{icon} *{alarm['AlarmName']}* → `{state}`\n{alarm.get('AlarmDescription') or ''}\n"
                f"_{alarm.get('NewStateReason', '')}_").strip()
    if subject == "recipeagent evals":
        head, _, rest = message.partition("\n\n")
        icon = ":rotating_light:" if "GATE FAILED" in head else ":test_tube:"
        return f"{icon} *Evals* — {head.strip()}\n```{rest.strip()[:2500]}```"
    if (subject and "budget" in subject.lower()) or "AWS Budget" in message:
        return f":moneybag: *{subject or 'AWS Budget notification'}*\n```{message.strip()[:2500]}```"
    return f":information_source: *{subject or 'AWS notification'}*\n```{message.strip()[:2500]}```"


def handler(event, _context):
    channel = get_optional("slack/ops_channel")
    for record in event.get("Records", []):
        sns = record.get("Sns", {})
        text = format_message(sns.get("Subject"), sns.get("Message", ""))
        if not channel:
            log.warning(json.dumps({"event": "ops_unrouted", "subject": sns.get("Subject")}))
            continue
        api.post(channel, text)          # raise on failure so SNS retries
    return {"ok": True}
