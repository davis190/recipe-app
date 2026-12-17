"""Daily report → the ops channel (SSM slack/ops_channel), on a schedule (infra/template.yaml, 13:00 UTC).
Invoke by hand with {"today": "yyyy-mm-dd"} to report on the day before that date."""

from __future__ import annotations

import json
import logging
from datetime import date

from recipeagent import reports
from recipeagent.secrets import get_optional
from recipeagent.slack import api

log = logging.getLogger()
log.setLevel(logging.INFO)


def handler(event, _context):
    today = date.fromisoformat(event["today"]) if isinstance(event, dict) and event.get("today") else None
    text = reports.build(today)
    channel = get_optional("slack/ops_channel")
    if not channel:
        log.warning(json.dumps({"event": "report_unrouted"}))
        return {"ok": False}
    api.post(channel, text)
    log.info(json.dumps({"event": "daily_report", "chars": len(text)}))
    return {"ok": True}
