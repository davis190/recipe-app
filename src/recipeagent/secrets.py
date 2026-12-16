"""SSM Parameter Store values (cached per container). Never log them.
Env var RECIPEAGENT_<NAME> (slashes → underscores, upper case) overrides — local dev and tests."""

from __future__ import annotations

import functools
import os

from recipeagent.settings import get_settings


@functools.cache
def _ssm():
    import boto3

    return boto3.client("ssm")


@functools.cache
def get_secret(name: str) -> str:
    env_key = "RECIPEAGENT_" + name.upper().replace("/", "_")
    if env_key in os.environ:
        return os.environ[env_key]
    if not get_settings().is_aws:                       # local / tests: env vars only, never AWS
        raise KeyError(name)
    return _ssm().get_parameter(Name=f"{get_settings().ssm_prefix}/{name}", WithDecryption=True)["Parameter"]["Value"]


def get_optional(name: str) -> str | None:
    try:
        return get_secret(name)
    except Exception:
        return None
