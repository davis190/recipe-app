"""healthagent client (SPEC §9). Cross-account `lambda:InvokeFunction` on healthagent's integrations function:
the web API and import worker assume HealthCallerRole (env HEALTH_CALLER_ROLE; the one role healthagent's
resource policy allows), so there are no API keys or shared secrets. Every request and response is checked against the shared
contract (`config/health_contract.json`, the same file as in the healthagent repo).

The function ARN comes from the stack (SSM `/recipeagent/health/function_arn` → env HEALTH_FUNCTION); "none" or
unset means the integration is off and nobody sees nutrition. Tests set `FAKE` to an in-memory healthagent twin.
"""

from __future__ import annotations

import functools
import json
import os
import uuid
from collections.abc import Callable

from recipeagent import contract

FAKE: Callable[[dict], dict] | None = None


class HealthError(Exception):
    """healthagent said no (not_linked, estimate_expired, bad_request) or couldn't answer (unavailable)."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def configured() -> bool:
    return FAKE is not None or os.environ.get("HEALTH_FUNCTION", "none") not in ("", "none")


def call(op: str, email: str, request_id: str | None = None, **fields) -> dict:
    if not configured():
        raise HealthError("unavailable", "healthagent isn't connected")
    req = {"op": op, "email": email, "request_id": request_id or uuid.uuid4().hex, **fields}
    contract.validate(op, "request", req)
    try:
        out = FAKE(req) if FAKE else _invoke(req)
    except Exception as e:
        raise HealthError("unavailable", type(e).__name__) from None
    if not out.get("ok"):
        raise HealthError(out.get("error") or "unavailable", out.get("message") or "")
    contract.validate(op, "response", out)
    return out


@functools.cache
def _client():
    import boto3

    c = boto3.client("sts").assume_role(RoleArn=os.environ["HEALTH_CALLER_ROLE"], RoleSessionName="recipeagent",
                                        DurationSeconds=3600)["Credentials"]
    from botocore.config import Config

    return boto3.client("lambda", aws_access_key_id=c["AccessKeyId"], aws_secret_access_key=c["SecretAccessKey"],
                        aws_session_token=c["SessionToken"],
                        config=Config(read_timeout=300, retries={"mode": "standard", "max_attempts": 1}))


def _invoke(req: dict) -> dict:
    try:
        r = _client().invoke(FunctionName=os.environ["HEALTH_FUNCTION"], Payload=json.dumps(req).encode())
    except Exception as e:
        if "ExpiredToken" in str(e):                       # a warm container outlived its role session
            _client.cache_clear()
            r = _client().invoke(FunctionName=os.environ["HEALTH_FUNCTION"], Payload=json.dumps(req).encode())
        else:
            raise
    if r.get("FunctionError"):
        raise RuntimeError("healthagent function error")
    return json.loads(r["Payload"].read())
