"""Tabular recipe layout (SPEC §4) — deterministic, from the step graph.

Ingredients run down column 0. Each step is a cell to the right spanning every row it combines; prep steps
(no inputs: "Preheat oven") are full-width rows above the grid. Rows are ordered by walking the graph depth-first
(step inputs before ingredient inputs), so every step's rows are contiguous. A step's column is 1 + the deepest
step it consumes; a row that skips columns gets an empty filler cell.

Output (all ints are 0-based grid coordinates; col 0 is the ingredient column):
  {"prep": [step ids], "rows": [ingredient ids], "ncols": n,
   "cells": [{"kind": "step"|"filler", "id": str|None, "row", "rowspan", "col", "colspan"}],
   "prefer": "table"|"list", "issues": [str]}
"""

from __future__ import annotations

MAX_STEP_COLUMNS = 8          # wider than this reads badly on a phone → default to the List view


def layout(recipe: dict) -> dict:
    ingredients = [i["id"] for i in recipe.get("ingredients") or []]
    ing_set = set(ingredients)
    steps = [s for s in recipe.get("steps") or []]
    prep = [s["id"] for s in steps if s.get("kind") == "prep" or not s.get("inputs")]
    graph = {s["id"]: list(s.get("inputs") or []) for s in steps if s["id"] not in prep}
    issues: list[str] = []
    empty = {"prep": prep, "rows": ingredients, "ncols": 1, "cells": [], "prefer": "list", "issues": issues}

    used_by: dict[str, list[str]] = {}
    for sid, inputs in graph.items():
        for x in inputs:
            used_by.setdefault(x, []).append(sid)
            if x not in ing_set and x not in graph:
                issues.append(f"step {sid} uses unknown input {x}")
    for x, users in used_by.items():
        if len(users) > 1:
            issues.append(f"{x} is used by more than one step ({', '.join(users)})")
    unused = [i for i in ingredients if i not in used_by]
    if unused:
        issues.append(f"ingredients not used by any step: {', '.join(unused)}")
    if issues or not graph:
        return empty | {"issues": issues or ["no steps combine ingredients"]}

    col: dict[str, int] = {}

    def column(sid: str, stack: tuple = ()) -> int:
        if sid in col:
            return col[sid]
        if sid in stack:
            raise ValueError(f"cycle through {sid}")
        sub = [column(x, (*stack, sid)) for x in graph[sid] if x in graph]
        col[sid] = 1 + max(sub, default=0)
        return col[sid]

    try:
        for sid in graph:
            column(sid)
    except ValueError as e:
        return empty | {"issues": [str(e)]}

    rows: list[str] = []
    span: dict[str, tuple[int, int]] = {}

    def ordered(sid: str) -> list[str]:
        ins = graph[sid]
        return [x for x in ins if x in graph] + [x for x in ins if x not in graph]

    def visit(sid: str) -> tuple[int, int]:
        start = len(rows)
        for x in ordered(sid):
            if x in graph:
                visit(x)
            else:
                rows.append(x)
        span[sid] = (start, len(rows) - 1)
        return span[sid]

    roots = [sid for sid in graph if sid not in used_by]
    for r in roots:
        visit(r)
    ncols = 1 + max(col.values())

    cells: list[dict] = []
    for sid in graph:
        c, (a, b) = col[sid], span[sid]
        cells.append({"kind": "step", "id": sid, "row": a, "rowspan": b - a + 1, "col": c, "colspan": 1})
        if c > 1:
            run: list[int] = []                       # consecutive ingredient rows share one filler
            for x in ordered(sid):
                if x in graph:
                    if col[x] < c - 1:
                        xa, xb = span[x]
                        cells.append(_filler(xa, xb, col[x] + 1, c - 1))
                else:
                    run.append(rows.index(x))
            for a2, b2 in _runs(run):
                cells.append(_filler(a2, b2, 1, c - 1))
    for r in roots:                                    # a component that finishes early leaves trailing space
        if col[r] < ncols - 1:
            a, b = span[r]
            cells.append(_filler(a, b, col[r] + 1, ncols - 1))
    for i, ing in enumerate(rows):                     # column 0: one cell per ingredient row
        cells.append({"kind": "ingredient", "id": ing, "row": i, "rowspan": 1, "col": 0, "colspan": 1})

    cells.sort(key=lambda x: (x["row"], x["col"]))
    prefer = "table" if ncols - 1 <= MAX_STEP_COLUMNS else "list"
    return {"prep": prep, "rows": rows, "ncols": ncols, "cells": cells, "prefer": prefer, "issues": []}


def _filler(a: int, b: int, c1: int, c2: int) -> dict:
    return {"kind": "filler", "id": None, "row": a, "rowspan": b - a + 1, "col": c1, "colspan": c2 - c1 + 1}


def _runs(idx: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for i in sorted(idx):
        if out and out[-1][1] == i - 1:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def coverage_ok(t: dict) -> bool:
    """Every grid slot covered exactly once — used by tests and as a guard before rendering."""
    if not t["cells"]:
        return True
    grid = [[0] * t["ncols"] for _ in t["rows"]]
    for c in t["cells"]:
        for r in range(c["row"], c["row"] + c["rowspan"]):
            for k in range(c["col"], c["col"] + c["colspan"]):
                grid[r][k] += 1
    return all(v == 1 for row in grid for v in row)
