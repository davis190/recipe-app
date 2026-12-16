"""The recipeagent ↔ healthagent integration contract (the same JSON file and this same module in both repos).

`validate(op, "request" | "response", obj)` checks a payload against the op's JSON Schema and raises ContractError
naming the first bad field. Only the schema keywords the contract uses are supported (no third-party validator in
the Lambda layer): type, const, enum, required, properties, additionalProperties, items, min/maxItems,
min/maxLength, minimum, maximum, exclusiveMinimum, maxProperties, $ref (#/$defs/…), oneOf.
"""

from __future__ import annotations

import functools
import json
from importlib import resources

CONTRACT_FILE = "health_contract.json"
PACKAGE = "recipeagent.config"


class ContractError(ValueError):
    pass


@functools.cache
def contract() -> dict:
    return json.loads(resources.files(PACKAGE).joinpath(CONTRACT_FILE).read_text())


def ops(direction: str | None = None) -> list[str]:
    return [k for k, v in contract()["ops"].items() if direction in (None, v["direction"])]


def validate(op: str, kind: str, obj) -> None:
    spec = contract()["ops"].get(op)
    if not spec:
        raise ContractError(f"unknown op {op!r}")
    _check(spec[kind], obj, "$")


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is(t: str, v) -> bool:
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, int | float) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t])


def _check(s: dict, v, path: str) -> None:
    if "$ref" in s:
        s = contract()["$defs"][s["$ref"].removeprefix("#/$defs/")]
    if "oneOf" in s:
        ok = 0
        for sub in s["oneOf"]:
            try:
                _check(sub, v, path)
                ok += 1
            except ContractError:
                pass
        if ok != 1:
            raise ContractError(f"{path}: matches {ok} of the allowed shapes, not exactly one")
        return
    if "const" in s and v != s["const"]:
        raise ContractError(f"{path}: must be {s['const']!r}")
    if "enum" in s and v not in s["enum"]:
        raise ContractError(f"{path}: must be one of {s['enum']}")
    if "type" in s:
        types = s["type"] if isinstance(s["type"], list) else [s["type"]]
        if not any(_is(t, v) for t in types):
            raise ContractError(f"{path}: must be {' or '.join(types)}")
    if isinstance(v, str):
        if len(v) < s.get("minLength", 0) or len(v) > s.get("maxLength", 10**9):
            raise ContractError(f"{path}: length out of range")
    if _is("number", v):
        if "minimum" in s and v < s["minimum"]:
            raise ContractError(f"{path}: below {s['minimum']}")
        if "maximum" in s and v > s["maximum"]:
            raise ContractError(f"{path}: above {s['maximum']}")
        if "exclusiveMinimum" in s and v <= s["exclusiveMinimum"]:
            raise ContractError(f"{path}: must be above {s['exclusiveMinimum']}")
    if isinstance(v, list):
        if len(v) < s.get("minItems", 0) or len(v) > s.get("maxItems", 10**9):
            raise ContractError(f"{path}: wrong number of items")
        for i, x in enumerate(v):
            if "items" in s:
                _check(s["items"], x, f"{path}[{i}]")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                raise ContractError(f"{path}.{k}: required")
        if len(v) > s.get("maxProperties", 10**9):
            raise ContractError(f"{path}: too many fields")
        props = s.get("properties", {})
        extra = s.get("additionalProperties", True)
        for k, x in v.items():
            if k in props:
                _check(props[k], x, f"{path}.{k}")
            elif extra is False:
                raise ContractError(f"{path}.{k}: not allowed")
            elif isinstance(extra, dict):
                _check(extra, x, f"{path}.{k}")
