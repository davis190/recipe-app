"""Report one model call to App Hub (vendored from davis190/app-hub clients/python; keep in sync). Vendor this file into an app (copy it; no dependency beyond boto3).

    from apphub_usage import report, tokens_from

    resp = bedrock.converse(modelId=MODEL, ...)
    report(app="healthagent", model=MODEL, tokens=tokens_from(resp),
           slack_user=user_id, slack_team=team_id, agent="assistant", feature="meal_photo",
           latency_ms=elapsed_ms)

What is sent: app, who (an email or a Slack user/team id), agent/feature names, model id, token counts,
ok, latency. Never prompts, responses or any other content.

It never raises and never blocks for long: a 2-second timeout, no retries, and any error is logged at debug
level and dropped — usage reporting must not break the app. Turn it off with APPHUB_USAGE=off.

Setup per app:
  * IAM: the calling role needs `events:PutEvents` on the bus ARN below (App Hub stack output UsageBusArn).
  * The app's account must be the one listed for it in App Hub's apps.yaml (events from other accounts are dropped).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

log = logging.getLogger("apphub_usage")
BUS = os.environ.get("APPHUB_USAGE_BUS", "")      # public repo: no ARN here — read from SSM at runtime instead
_client = None
_bus_read = False


def _bus() -> str:
    """The bus ARN: APPHUB_USAGE_BUS, else the SSM parameter named in APPHUB_USAGE_BUS_PARAM (read once per container)."""
    global BUS, _bus_read
    if BUS or _bus_read:
        return BUS
    _bus_read = True
    name = os.environ.get("APPHUB_USAGE_BUS_PARAM")
    if name:
        try:
            import boto3

            BUS = boto3.client("ssm").get_parameter(Name=name)["Parameter"]["Value"]
        except Exception as e:  # no bus → no reporting; never break the app
            log.debug("apphub usage bus unreadable: %s", type(e).__name__)
    return BUS


def _events():
    global _client
    if _client is None:
        import boto3
        from botocore.config import Config

        _client = boto3.client("events", region_name="us-east-1",
                               config=Config(connect_timeout=2, read_timeout=2, retries={"max_attempts": 1}))
    return _client


def _get(obj: Any, *names: str) -> int:
    for n in names:
        v = obj.get(n) if isinstance(obj, dict) else getattr(obj, n, None)
        if v is not None:
            try:
                return int(v)
            except (TypeError, ValueError):
                return 0
    return 0


def tokens_from(result: Any) -> dict[str, int]:
    """Token counts from a Bedrock Converse response, a Strands AgentResult, or an Anthropic SDK message."""
    usage: Any = None
    if isinstance(result, dict):
        usage = result.get("usage")                                  # bedrock-runtime converse()
    if usage is None and getattr(result, "metrics", None) is not None:
        usage = getattr(result.metrics, "accumulated_usage", None)   # strands AgentResult
    if usage is None:
        usage = getattr(result, "usage", None)                       # anthropic Message
    if usage is None:
        return {}
    return {
        "input": _get(usage, "inputTokens", "input_tokens"),
        "output": _get(usage, "outputTokens", "output_tokens"),
        "cache_read": _get(usage, "cacheReadInputTokens", "cacheReadInputTokenCount", "cache_read_input_tokens"),
        "cache_write": _get(usage, "cacheWriteInputTokens", "cacheWriteInputTokenCount", "cache_creation_input_tokens"),
    }


def report(*, app: str, model: str, tokens: dict[str, int] | None = None, email: str | None = None,
           slack_user: str | None = None, slack_team: str | None = None, agent: str | None = None,
           feature: str | None = None, ok: bool = True, latency_ms: int | None = None) -> None:
    if os.environ.get("APPHUB_USAGE", "").lower() == "off" or not _bus():
        return
    user: dict[str, str] = {}
    if email:
        user["email"] = email
    elif slack_user:
        user = {"slack": slack_user, **({"slack_team": slack_team} if slack_team else {})}
    detail = {"v": 1, "app": app, "user": user, "agent": agent, "feature": feature, "model": model,
              "tokens": tokens or {}, "ok": ok, "latency_ms": latency_ms}
    try:
        r = _events().put_events(Entries=[{"Source": "apphub.usage", "DetailType": "llm.call",
                                           "Detail": json.dumps(detail), "EventBusName": _bus()}])
        if r.get("FailedEntryCount"):
            log.debug("apphub usage event not accepted: %s", r["Entries"][0].get("ErrorCode"))
    except Exception as e:  # never let reporting break the app
        log.debug("apphub usage event failed: %s", type(e).__name__)
