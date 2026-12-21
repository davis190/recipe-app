"""Claude on Amazon Bedrock — one function per use: structured JSON for a role from config/models.json.

Endpoints: "mantle" (Claude in Amazon Bedrock, Messages API, AnthropicBedrockMantle) or "runtime" (bedrock-runtime,
AnthropicBedrock) for models only served there. Credentials come from the Lambda role (SigV4).
A role's fallbacks are tried, in order, when its model is unavailable to the account or declines (refusal).
Tests set `FAKE` to a function (role, system, content) → dict, or `FAKE_ROLES[role]` for one role (checked first).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
from dataclasses import dataclass
from importlib import resources

log = logging.getLogger()
FAKE = None
FAKE_ROLES: dict = {}


class ModelError(Exception):
    """User-safe message; details are logged without content."""


@dataclass
class Result:
    data: dict
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    ms: int


@functools.cache
def config() -> dict:
    return json.loads(resources.files("recipeagent.config").joinpath("models.json").read_text())


@functools.cache
def prompt(name: str) -> str:
    return resources.files("recipeagent.prompts").joinpath(f"{name}.md").read_text()


@functools.cache
def _client(endpoint: str):
    region = os.environ.get("AWS_REGION", "us-east-1")
    if endpoint == "runtime":
        from anthropic import AnthropicBedrock

        return AnthropicBedrock(aws_region=region, max_retries=2)
    from anthropic import AnthropicBedrockMantle

    return AnthropicBedrockMantle(aws_region=region, max_retries=2)


def cost(model: str, tin: int, tout: int) -> float:
    pin, pout = config()["prices"].get(model, [5.0, 25.0])
    return (tin * pin + tout * pout) / 1_000_000


def _report(role: str, model: str, msg, ms: int, pid: str | None) -> None:
    """App Hub usage event for one model call: who (their sign-in email), role, model, tokens. Never content;
    never fails the call."""
    try:
        from recipeagent import apphub_usage
        from recipeagent.domain import people

        email = (people.get(pid) or {}).get("email") if pid else None
        apphub_usage.report(app="recipeagent", model=model, tokens=apphub_usage.tokens_from(msg), email=email,
                            agent=role, feature=role, ok=msg.stop_reason not in ("refusal", "max_tokens"),
                            latency_ms=ms)
    except Exception as e:
        log.warning(json.dumps({"event": "apphub_report_failed", "error": type(e).__name__}))


def structured(role: str, system: str, content: list[dict], schema: dict, pid: str | None = None) -> Result:
    """Run `role` and return JSON matching `schema` (structured outputs). Raises ModelError.
    `pid` (who it's for) only labels the App Hub usage event."""
    if fake := FAKE_ROLES.get(role) or FAKE:
        return Result(fake(role, system, content), "fake", 0, 0, 0.0, 0)
    import anthropic

    cfg = config()
    chain = [cfg["roles"][role], *cfg.get("fallbacks", {}).get(role, [])]
    last = "unavailable"
    for spec in chain:
        t0 = time.time()
        try:
            extra = {"thinking": {"type": spec["thinking"]}} if spec.get("thinking") else {}
            oc = {"format": {"type": "json_schema", "schema": schema}}
            if spec.get("effort"):                     # some models (eval candidates) don't take effort
                oc["effort"] = spec["effort"]
            with _client(spec["endpoint"]).messages.stream(
                model=spec["model"], max_tokens=spec["max_tokens"], system=system,
                messages=[{"role": "user", "content": content}], output_config=oc, **extra,
            ) as stream:
                msg = stream.get_final_message()
        except (anthropic.PermissionDeniedError, anthropic.NotFoundError) as e:
            log.warning(json.dumps({"event": "model_unavailable", "role": role, "model": spec["model"],
                                    "status": e.status_code}))
            last = "unavailable"
            continue
        except anthropic.APIStatusError as e:
            log.warning(json.dumps({"event": "model_error", "role": role, "model": spec["model"],
                                    "status": e.status_code}))
            raise ModelError("The recipe reader is having trouble right now. Try again in a minute.") from None
        except anthropic.APIConnectionError:
            raise ModelError("Couldn't reach the recipe reader. Try again in a minute.") from None
        ms = int((time.time() - t0) * 1000)
        u = msg.usage
        log.info(json.dumps({"event": "model_call", "role": role, "model": spec["model"], "stop": msg.stop_reason,
                             "in": u.input_tokens, "out": u.output_tokens, "ms": ms}))
        _report(role, spec["model"], msg, ms, pid)
        if msg.stop_reason == "refusal":
            last = "refusal"
            continue
        if msg.stop_reason == "max_tokens":
            raise ModelError("That source is too long to read in one go.")
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise ModelError("The recipe reader returned something unreadable. Try again.") from None
        return Result(data, spec["model"], u.input_tokens, u.output_tokens,
                      cost(spec["model"], u.input_tokens, u.output_tokens), ms)
    if last == "refusal":
        raise ModelError("The recipe reader declined to process this source.")
    raise ModelError("No recipe model is available to this account yet.")
