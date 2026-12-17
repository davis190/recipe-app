"""Key-value access to the two DynamoDB tables, with an in-memory twin for tests and evals.

Tables (pk/sk strings):
  data    canonical owner records — PK=OWNER#<team>#<user>, SK per entity (see domain/*). No TTL on ledger rows.
  events  operational: event claims/outbox, dedupe keys, caches, usage. TTL attribute `ttl`.

Conditional writes are the only concurrency primitive: put_new (attribute_not_exists) and put_if_revision
(optimistic revision check). Both backends implement identical semantics so tests exercise the real rules.
"""

from __future__ import annotations

import functools
import json
import threading
from decimal import Decimal

from recipeagent.settings import get_settings


class Conflict(Exception):
    """A conditional write lost (record exists / revision moved)."""


def _to_ddb(obj):
    return json.loads(json.dumps(obj, default=str), parse_float=Decimal)


def _from_ddb(obj):
    if isinstance(obj, list):
        return [_from_ddb(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _from_ddb(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return int(obj) if obj == obj.to_integral_value() and "." not in str(obj) and "E" not in str(obj) else float(obj)
    return obj


class Table:
    def get(self, pk: str, sk: str) -> dict | None: ...
    def put(self, item: dict) -> None: ...
    def put_new(self, item: dict) -> None: ...                    # raises Conflict if exists
    def put_if_revision(self, item: dict, expected: int) -> None: ...  # raises Conflict on mismatch
    def query(self, pk: str, prefix: str = "", *, start: str | None = None, end: str | None = None,
              reverse: bool = False, limit: int | None = None) -> list[dict]: ...
    def delete(self, pk: str, sk: str) -> None: ...
    def scan(self) -> list[dict]: ...                             # every row — the daily report only
    def update_if(self, pk: str, sk: str, updates: dict, condition: dict) -> dict: ...  # raises Conflict


class MemoryTable(Table):
    def __init__(self):
        self.rows: dict[tuple[str, str], dict] = {}
        self.lock = threading.Lock()

    def get(self, pk, sk):
        row = self.rows.get((pk, sk))
        return json.loads(json.dumps(row)) if row is not None else None

    def put(self, item):
        with self.lock:
            self.rows[(item["pk"], item["sk"])] = json.loads(json.dumps(item, default=str))

    def put_new(self, item):
        with self.lock:
            if (item["pk"], item["sk"]) in self.rows:
                raise Conflict(f"{item['pk']}/{item['sk']} exists")
            self.rows[(item["pk"], item["sk"])] = json.loads(json.dumps(item, default=str))

    def put_if_revision(self, item, expected):
        with self.lock:
            cur = self.rows.get((item["pk"], item["sk"]))
            if not cur or cur.get("revision") != expected:
                raise Conflict(f"{item['pk']}/{item['sk']} revision is {cur and cur.get('revision')}, expected {expected}")
            self.rows[(item["pk"], item["sk"])] = json.loads(json.dumps(item, default=str))

    def query(self, pk, prefix="", *, start=None, end=None, reverse=False, limit=None):
        rows = [r for (p, s), r in self.rows.items() if p == pk and s.startswith(prefix)
                and (start is None or s >= start) and (end is None or s <= end)]
        rows.sort(key=lambda r: r["sk"], reverse=reverse)
        return json.loads(json.dumps(rows[:limit] if limit else rows))

    def delete(self, pk, sk):
        with self.lock:
            self.rows.pop((pk, sk), None)

    def scan(self):
        with self.lock:
            return json.loads(json.dumps(list(self.rows.values())))

    def update_if(self, pk, sk, updates, condition):
        with self.lock:
            cur = self.rows.get((pk, sk))
            for k, v in condition.items():
                if k == "_exists":
                    if bool(cur) != v:
                        raise Conflict(f"{pk}/{sk} exists={bool(cur)}")
                    continue
                actual = (cur or {}).get(k)
                if isinstance(v, tuple) and v[0] == "lt":
                    if actual is not None and not actual < v[1]:
                        raise Conflict(f"{k}={actual} not < {v[1]}")
                elif isinstance(v, tuple) and v[0] == "in":
                    if actual not in v[1]:
                        raise Conflict(f"{k}={actual} not in {v[1]}")
                elif actual != v:
                    raise Conflict(f"{k}={actual} != {v}")
            row = dict(cur or {"pk": pk, "sk": sk})
            row.update(json.loads(json.dumps(updates, default=str)))
            self.rows[(pk, sk)] = row
            return json.loads(json.dumps(row))


class DynamoTable(Table):
    def __init__(self, name: str):
        import boto3

        self.t = boto3.resource("dynamodb").Table(name)
        self.cce = self.t.meta.client.exceptions.ConditionalCheckFailedException

    def get(self, pk, sk):
        item = self.t.get_item(Key={"pk": pk, "sk": sk}, ConsistentRead=True).get("Item")
        return _from_ddb(item) if item else None

    def put(self, item):
        self.t.put_item(Item=_to_ddb(item))

    def put_new(self, item):
        try:
            self.t.put_item(Item=_to_ddb(item), ConditionExpression="attribute_not_exists(pk)")
        except self.cce as e:
            raise Conflict(str(e)) from e

    def put_if_revision(self, item, expected):
        try:
            self.t.put_item(Item=_to_ddb(item), ConditionExpression="revision = :r",
                            ExpressionAttributeValues={":r": expected})
        except self.cce as e:
            raise Conflict(str(e)) from e

    def query(self, pk, prefix="", *, start=None, end=None, reverse=False, limit=None):
        from boto3.dynamodb.conditions import Key

        cond = Key("pk").eq(pk)
        if start is not None or end is not None:
            cond &= Key("sk").between(start or prefix, end or (prefix + "￿"))
        elif prefix:
            cond &= Key("sk").begins_with(prefix)
        kw = {"KeyConditionExpression": cond, "ScanIndexForward": not reverse, "ConsistentRead": True}
        out: list[dict] = []
        while True:
            if limit:
                kw["Limit"] = limit - len(out)
            resp = self.t.query(**kw)
            out += [_from_ddb(i) for i in resp.get("Items", [])]
            if "LastEvaluatedKey" not in resp or (limit and len(out) >= limit):
                return out
            kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def delete(self, pk, sk):
        self.t.delete_item(Key={"pk": pk, "sk": sk})

    def scan(self):
        out, kw = [], {}
        while True:
            resp = self.t.scan(**kw)
            out += [_from_ddb(i) for i in resp.get("Items", [])]
            if "LastEvaluatedKey" not in resp:
                return out
            kw["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def update_if(self, pk, sk, updates, condition):
        names, values, sets, conds = {}, {}, [], []
        for i, (k, v) in enumerate(updates.items()):
            names[f"#u{i}"] = k
            values[f":u{i}"] = _to_ddb(v)
            sets.append(f"#u{i} = :u{i}")
        for i, (k, v) in enumerate(condition.items()):
            if k == "_exists":
                conds.append("attribute_exists(pk)" if v else "attribute_not_exists(pk)")
                continue
            names[f"#c{i}"] = k
            if isinstance(v, tuple) and v[0] == "lt":
                values[f":c{i}"] = _to_ddb(v[1])
                conds.append(f"(attribute_not_exists(#c{i}) OR #c{i} < :c{i})")
            elif isinstance(v, tuple) and v[0] == "in":
                parts = []
                for j, opt in enumerate(v[1]):
                    if opt is None:
                        parts.append(f"attribute_not_exists(#c{i})")
                    else:
                        values[f":c{i}_{j}"] = _to_ddb(opt)
                        parts.append(f"#c{i} = :c{i}_{j}")
                conds.append("(" + " OR ".join(parts) + ")")
            else:
                values[f":c{i}"] = _to_ddb(v)
                conds.append(f"#c{i} = :c{i}")
        kw = {"Key": {"pk": pk, "sk": sk}, "UpdateExpression": "SET " + ", ".join(sets),
              "ExpressionAttributeNames": names, "ExpressionAttributeValues": values, "ReturnValues": "ALL_NEW"}
        if conds:
            kw["ConditionExpression"] = " AND ".join(conds)
        try:
            return _from_ddb(self.t.update_item(**kw)["Attributes"])
        except self.cce as e:
            raise Conflict(str(e)) from e


_memory: dict[str, MemoryTable] = {}


@functools.cache
def _dynamo(name: str) -> DynamoTable:
    return DynamoTable(name)


def data() -> Table:
    s = get_settings()
    return _dynamo(s.data_table) if s.data_table else _memory.setdefault("data", MemoryTable())


def events() -> Table:
    s = get_settings()
    return _dynamo(s.events_table) if s.events_table else _memory.setdefault("events", MemoryTable())


def reset_memory() -> None:
    """Tests/evals: start from empty in-memory tables."""
    _memory.clear()
