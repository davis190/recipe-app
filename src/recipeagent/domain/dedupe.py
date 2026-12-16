"""Duplicate detection. Same source URL is exact (recipes.find_by_source, asked before importing). This module
catches the same dish arriving another way — a photo of a recipe you imported from its site, or a repost — by
comparing ingredient sets and titles. It only *flags* ("looks like one you have"); nothing is merged or blocked.
"""

from __future__ import annotations

import re

STOP = {"and", "or", "of", "the", "a", "an", "with", "for", "to", "in", "fresh", "large", "small", "medium",
        "chopped", "diced", "minced", "sliced", "ground", "unsalted", "salted", "optional", "plus", "more",
        "best", "easy", "recipe", "homemade", "my", "perfect", "ultimate"}


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z]+", (text or "").lower()):
        if len(w) > 4 and w.endswith("ies"):          # brownies, brownie → browny; berries → berry
            w = w[:-3] + "y"
        elif len(w) > 4 and w.endswith("ie"):
            w = w[:-2] + "y"
        elif len(w) > 3 and w.endswith("es") and w[-3] in "sxz":
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if w not in STOP and len(w) > 1:
            out.append(w)
    return out


def fingerprint(doc: dict) -> list[str]:
    """Ingredient words (sorted, unique): the core of what the dish is."""
    return sorted({w for i in doc.get("ingredients") or [] for w in words(i.get("item") or "")})


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def similar(title_a: str, fp_a: list[str], title_b: str, fp_b: list[str]) -> bool:
    a, b = set(fp_a), set(fp_b)
    if min(len(a), len(b)) < 4:
        return False
    ing = _jaccard(a, b)
    ttl = _jaccard(set(words(title_a)), set(words(title_b)))
    return ing >= 0.85 or (ing >= 0.6 and ttl >= 0.5)
