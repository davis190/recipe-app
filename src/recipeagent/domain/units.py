"""Quantities and units — all conversion and scaling math lives here (the model never does arithmetic).

- Units normalize to a canonical key with a dimension: volume (ml), mass (g), or count/other (no conversion).
- Volume ↔ volume and mass ↔ mass convert exactly. Volume → mass needs a known density; unknown → no grams.
- Display: US quantities snap to kitchen fractions (⅛, ¼, ⅓, ½, ⅔, ¾); metric rounds sensibly.
- Temperatures: °F ↔ °C, oven temperatures rounded to 5.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

ML = {"tsp": 4.92892, "tbsp": 14.7868, "fl oz": 29.5735, "cup": 236.588, "pint": 473.176, "quart": 946.353,
      "gallon": 3785.41, "ml": 1.0, "l": 1000.0}
G = {"oz": 28.3495, "lb": 453.592, "g": 1.0, "kg": 1000.0}

_ALIASES = {
    "teaspoon": "tsp", "teaspoons": "tsp", "tsp": "tsp", "tsps": "tsp", "t": "tsp",
    "tablespoon": "tbsp", "tablespoons": "tbsp", "tbsp": "tbsp", "tbsps": "tbsp", "tbs": "tbsp", "tbl": "tbsp", "T": "tbsp",
    "cup": "cup", "cups": "cup", "c": "cup",
    "fluid ounce": "fl oz", "fluid ounces": "fl oz", "fl oz": "fl oz", "fl. oz": "fl oz", "fl.oz": "fl oz",
    "pint": "pint", "pints": "pint", "pt": "pint", "quart": "quart", "quarts": "quart", "qt": "quart",
    "gallon": "gallon", "gallons": "gallon", "gal": "gallon",
    "milliliter": "ml", "milliliters": "ml", "millilitre": "ml", "millilitres": "ml", "ml": "ml", "mls": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l", "l": "l",
    "ounce": "oz", "ounces": "oz", "oz": "oz", "pound": "lb", "pounds": "lb", "lb": "lb", "lbs": "lb",
    "gram": "g", "grams": "g", "g": "g", "gr": "g", "kilogram": "kg", "kilograms": "kg", "kg": "kg",
}

# grams per US cup for common baking ingredients (King Arthur weight chart). Matched on the item text.
DENSITY_G_PER_CUP = [
    (("all-purpose flour", "all purpose flour", "ap flour", "plain flour"), 120),
    (("bread flour",), 120), (("cake flour",), 113), (("whole wheat flour",), 113),
    (("brown sugar",), 213), (("powdered sugar", "confectioners", "icing sugar"), 113),
    (("granulated sugar", "white sugar", "caster sugar"), 198), (("sugar",), 198),
    (("butter",), 227), (("cocoa",), 84), (("rolled oats", "old-fashioned oats"), 89),
    (("honey",), 336), (("maple syrup",), 312), (("milk",), 227), (("water",), 236),
    (("vegetable oil", "canola oil", "olive oil", "oil"), 198), (("rice",), 198),
    (("chocolate chips",), 170), (("kosher salt",), 144), (("table salt", "salt"), 288),
    (("baking soda",), 288), (("baking powder",), 192),
]


@dataclass(frozen=True)
class Unit:
    key: str           # canonical key ("cup", "g", "clove", …)
    dim: str           # volume | mass | other


def unit(raw: str | None) -> Unit | None:
    if not raw:
        return None
    s = raw.strip().rstrip(".")
    key = _ALIASES.get(s) or _ALIASES.get(s.lower())
    if key in ML:
        return Unit(key, "volume")
    if key in G:
        return Unit(key, "mass")
    return Unit(s.lower(), "other")


def density(item: str | None) -> float | None:
    """Grams per US cup for an ingredient, or None if unknown (never guessed)."""
    text = (item or "").lower()
    for names, g in DENSITY_G_PER_CUP:
        if any(n in text for n in names):
            return float(g)
    return None


def to_ml(qty: float, u: Unit) -> float | None:
    return qty * ML[u.key] if u.dim == "volume" else None


def to_g(qty: float, u: Unit, item: str | None = None) -> float | None:
    if u.dim == "mass":
        return qty * G[u.key]
    if u.dim == "volume" and (d := density(item)):
        return qty * ML[u.key] / ML["cup"] * d
    return None


# ── formatting ──────────────────────────────────────────────────────────────
_FRACTIONS = [(1 / 8, "1/8"), (1 / 4, "1/4"), (1 / 3, "1/3"), (3 / 8, "3/8"), (1 / 2, "1/2"), (5 / 8, "5/8"),
              (2 / 3, "2/3"), (3 / 4, "3/4"), (7 / 8, "7/8")]


def fmt_us(x: float) -> str:
    """Kitchen fraction: 0.25 → '1/4', 1.5 → '1 1/2', 0.33 → '1/3'. Rounds to the nearest eighth/third."""
    if x <= 0:
        return "0"
    whole = math.floor(x + 1e-9)
    frac = x - whole
    v, label = min([(0.0, ""), *_FRACTIONS, (1.0, "")], key=lambda c: abs(frac - c[0]))
    if v == 1.0:
        whole += 1
    if whole == 0 and not label:
        return _fmt_small(x)                      # e.g. 0.03 — too small for a kitchen fraction
    return f"{whole} {label}" if whole and label else (label or str(whole))


def _fmt_small(x: float) -> str:
    return f"{x:.2g}"


def fmt_metric(x: float, unit_key: str, *, exact: bool = False) -> str:
    """Metric amount. Converted values round to kitchen-friendly steps; `exact` (a value the source states)
    only drops float noise, so "106 g" in the source never shows as "105 g"."""
    if unit_key in ("g", "ml"):
        if x >= 1000:
            return f"{x / 1000:.2f}".rstrip("0").rstrip(".") + (" kg" if unit_key == "g" else " L")
        if exact:
            return f"{round(x, 1):g} {unit_key}"
        if x >= 100:
            return f"{round(x / 5) * 5:.0f} {unit_key}"
        if x >= 10:
            return f"{round(x):.0f} {unit_key}"
        return f"{round(x, 1):g} {unit_key}"
    return f"{x:g} {unit_key}"


def fmt_number(x: float) -> str:
    return f"{round(x, 2):g}"


def best_us_volume(ml: float) -> tuple[float, str]:
    """Pick the kitchen unit that reads best for a volume."""
    for key, lo in (("cup", 59.0), ("tbsp", 14.0), ("tsp", 0.0)):
        if ml >= lo:
            return ml / ML[key], key
    return ml / ML["tsp"], "tsp"


def best_us_mass(g: float) -> tuple[float, str]:
    return (g / G["lb"], "lb") if g >= 453 else (g / G["oz"], "oz")


# ── temperatures & times ────────────────────────────────────────────────────

def f_to_c(f: float) -> int:
    return int(round((f - 32) * 5 / 9 / 5) * 5)


def c_to_f(c: float) -> int:
    return int(round((c * 9 / 5 + 32) / 5) * 5)


_ISO_DUR = re.compile(r"^P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$", re.I)


def iso_minutes(value: str | None) -> int | None:
    """schema.org durations ('PT1H30M') → minutes. None for anything unparseable or zero."""
    m = _ISO_DUR.match((value or "").strip())
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    total = round(d * 1440 + h * 60 + mi + s / 60)
    return total or None


def fmt_minutes(lo: int | None, hi: int | None = None) -> str | None:
    def one(m: int) -> str:
        h, mm = divmod(int(m), 60)
        return f"{h} hr {mm} min" if h and mm else f"{h} hr" if h else f"{mm} min"
    if lo is None:
        return None
    if hi and hi != lo:
        return f"{lo} to {hi} min" if hi < 60 else f"{one(lo)} to {one(hi)}"
    return one(lo)
