"""Per-person and global daily limits (sign-up is open to any Google account — SPEC §10).

Counters live in the events table (TTL 40 days): pk USAGE#<yyyy-mm-dd>, sk PERSON#<pid> | ALL — imports, drafts,
nutrition, carts, usd (the app's estimate of model spend) and seen_web / seen_slack (active that day). The daily
report (reports.py) reads them.
Read-modify-write is fine at this scale; a race can overshoot a cap by one request, never more.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

from recipeagent import db
from recipeagent.domain.errors import DomainError

IMPORTS_PER_DAY = 30
DRAFTS_PER_DAY = 40             # suggested variations
USER_USD_PER_DAY = 1.00
GLOBAL_USD_PER_DAY = 5.00


class LimitReached(DomainError):
    status = 429


def _day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _row(sk: str) -> dict:
    return db.events().get(f"USAGE#{_day()}", sk) or {"pk": f"USAGE#{_day()}", "sk": sk, "imports": 0, "drafts": 0, "usd": 0.0}


def check_import(pid: str) -> None:
    me, everyone = _row(f"PERSON#{pid}"), _row("ALL")
    if me["imports"] >= IMPORTS_PER_DAY:
        raise LimitReached(f"You've imported {IMPORTS_PER_DAY} recipes today — the limit resets at midnight UTC.")
    if me["usd"] >= USER_USD_PER_DAY or everyone["usd"] >= GLOBAL_USD_PER_DAY:
        raise LimitReached("Recipe reading is paused for today (daily spending cap). It resets at midnight UTC.")


def check_draft(pid: str) -> None:
    me, everyone = _row(f"PERSON#{pid}"), _row("ALL")
    if me.get("drafts", 0) >= DRAFTS_PER_DAY:
        raise LimitReached(f"You've asked for {DRAFTS_PER_DAY} suggestions today — the limit resets at midnight UTC.")
    if me["usd"] >= USER_USD_PER_DAY or everyone["usd"] >= GLOBAL_USD_PER_DAY:
        raise LimitReached("Suggestions are paused for today (daily spending cap). It resets at midnight UTC.")


def can_spend(pid: str) -> bool:
    """Under both daily spend caps (for optional model calls like tagging, which skip rather than fail)."""
    return _row(f"PERSON#{pid}")["usd"] < USER_USD_PER_DAY and _row("ALL")["usd"] < GLOBAL_USD_PER_DAY


def record(pid: str, *, imports: int = 0, drafts: int = 0, nutrition: int = 0, carts: int = 0,
           usd: float = 0.0) -> None:
    ttl = int(time.time()) + 40 * 86400
    for sk in (f"PERSON#{pid}", "ALL"):
        r = _row(sk)
        r["imports"] += imports
        r["drafts"] = r.get("drafts", 0) + drafts
        r["nutrition"] = r.get("nutrition", 0) + nutrition      # estimates asked of healthagent (it pays the model)
        r["carts"] = r.get("carts", 0) + carts                  # grocery lists sent to a store cart
        r["usd"] = round(r["usd"] + usd, 6)
        r["ttl"] = ttl
        db.events().put(r)


def nutrition_today(pid: str) -> int:
    return _row(f"PERSON#{pid}").get("nutrition", 0)


def today(pid: str) -> dict:
    r = _row(f"PERSON#{pid}")
    return {"imports": r["imports"], "imports_limit": IMPORTS_PER_DAY}


def seen(pid: str, via: str) -> None:
    """Mark the person active today (via "web" or "slack") — one write per person, channel and day, for the report."""
    r = _row(f"PERSON#{pid}")
    if r.get(f"seen_{via}"):
        return
    r[f"seen_{via}"] = 1
    r["ttl"] = int(time.time()) + 40 * 86400
    db.events().put(r)


def day_rows(day: str) -> list[dict]:
    """Every counter row for a day (yyyy-mm-dd): PERSON#<pid> rows and ALL."""
    return db.events().query(f"USAGE#{day}")
