"""Ids, emails, names, timestamps."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime

from recipeagent.domain.errors import Invalid

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def email(value: str | None) -> str:
    e = (value or "").strip().lower()
    if not _EMAIL.match(e) or len(e) > 254:
        raise Invalid("That doesn't look like an email address.")
    return e


def name(value: str | None, *, what: str = "Name", max_len: int = 80) -> str:
    n = " ".join((value or "").split())
    if not n:
        raise Invalid(f"{what} is required.")
    if len(n) > max_len:
        raise Invalid(f"{what} is too long (max {max_len}).")
    return n
