"""Cookbook roles. Every read and write checks the caller's membership here — never a request parameter.

Recipe-level rules (owner-only variations, rating visibility) are added with recipes; see SPEC §2 and §7.
"""

from __future__ import annotations

from recipeagent.domain.errors import Forbidden, NotFound

ROLES = ("viewer", "editor", "owner")
RANK = {r: i for i, r in enumerate(ROLES)}
SHAREABLE_ROLES = ("viewer", "editor")


def at_least(role: str | None, needed: str) -> bool:
    return role is not None and RANK.get(role, -1) >= RANK[needed]


def require(role: str | None, needed: str) -> None:
    """Non-members get NotFound (don't reveal that a cookbook exists); members without the role get Forbidden."""
    if role is None:
        raise NotFound("Cookbook not found.")
    if not at_least(role, needed):
        raise Forbidden(f"You need {needed} access for that.")
