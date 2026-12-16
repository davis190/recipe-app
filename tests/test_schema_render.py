"""Normalization (grounding, provenance, derived values, review list) and the display view."""

import copy
import json
from pathlib import Path

from recipeagent.domain import render, schema, table

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())["recipes"][0]


def doc(draft=None, source=SOURCE, **kw):
    return schema.normalize(copy.deepcopy(draft or DRAFT), source, **kw)


def test_brownie_normalizes_cleanly():
    d = doc()
    assert d["title"] == "Espresso Brownies" and d["table_issues"] == []
    assert all(i["prov"] == "stated" for i in d["ingredients"])
    assert d["ingredients"][0]["metric"] == {"qty": 115, "unit": "g", "prov": "stated"}
    assert d["times"]["cook"] == {"min": 30, "max": 40, "prov": "stated", "evidence": "30 to 40 min"}
    fields = [r["field"] for r in d["review"]]
    assert fields == ["servings", "times.total", "general"]          # nothing invented, mismatch flagged
    assert [e["name"] for e in d["equipment"]] == ["8x8-in pan"]     # inferred without evidence dropped
    assert d["steps"][1]["temp"] == {"f": 350, "c": 170, "prov": "stated"}
    assert table.layout(d)["prefer"] == "table"


def test_ungrounded_lines_and_mismatched_quantities_are_flagged():
    draft = copy.deepcopy(DRAFT)
    draft["ingredients"][1]["text"] = "1 cup brown sugar, packed"            # not in the source
    draft["ingredients"][2]["qty"] = 2                                       # line says 1/4
    d = doc(draft)
    assert d["ingredients"][1]["prov"] == "unverified"
    reasons = {r["field"]: r["reason"] for r in d["review"]}
    assert "couldn't find" in reasons["ingredients.i2"]
    assert "doesn't match" in reasons["ingredients.i3.qty"]


def test_metric_claimed_by_model_must_be_in_the_line_else_derived_by_code():
    draft = copy.deepcopy(DRAFT)
    draft["ingredients"][5]["metric_qty"] = 999                              # not in "1/2 cup (80 g) …"
    d = doc(draft)
    assert d["ingredients"][5]["metric"] == {"qty": 60.0, "unit": "g", "prov": "derived"}   # 1/2 cup AP flour


def test_missing_amounts_and_derived_total_time():
    draft = copy.deepcopy(DRAFT)
    draft["ingredients"][8].update(qty=None, amount="not_given", text="table salt")
    draft["times"]["prep"] = {"min": 15, "max": None, "prov": "stated", "evidence": "x"}
    d = doc(draft, source=SOURCE + "\ntable salt")
    assert d["ingredients"][8]["qty"] is None
    assert any(r["field"] == "ingredients.i9.qty" for r in d["review"])
    assert d["times"]["total"] == {"min": 45, "max": 55, "prov": "derived"}


def test_jsonld_times_win():
    d = doc(jsonld_times={"total": 50})
    assert d["times"]["total"]["min"] == 50 and d["times"]["total"]["prov"] == "stated"


def test_render_both_systems_and_scaling():
    d = doc()
    v = render.view(d)
    amounts = [i["amount"] for i in v["ingredients"]]
    assert amounts[:3] == ["4 oz (115 g)", "1 cup (200 g)", "1/4 tsp (2.5 ml)"]
    assert amounts[6] == "1/3 cup (80 g)"
    v2 = render.view(d, scale=2, system="us")
    assert [i["amount"] for i in v2["ingredients"]][:3] == ["8 oz", "2 cups", "1/2 tsp"]
    assert v2["steps"][1]["temp"] == "350°F"
    v3 = render.view(d, scale=0.5, system="metric")
    assert [i["amount"] for i in v3["ingredients"]][:2] == ["58 g", "100 g"]
    assert v["times"]["cook"]["text"] == "30 to 40 min"


def test_render_metric_source_offers_us():
    ing = {"qty": 250, "unit": "g", "item": "flour", "amount": "stated"}
    assert render.amount(ing) == "250 g (8 7/8 oz)"
    assert render.amount({"qty": None, "amount": "to_taste"}) == "to taste"
    assert render.amount({"qty": 1, "qty_max": 2, "unit": "tbsp", "amount": "stated"}, system="us") == "1–2 tbsp"


def test_prep_steps_are_dropped_from_inputs_and_units_display_canonically():
    draft = copy.deepcopy(DRAFT)
    draft["steps"][-1]["inputs"] = ["p1", "p2", "s4"]            # what the live model did
    draft["ingredients"][2]["unit"] = "tsp."
    d = doc(draft)
    assert d["steps"][-1]["inputs"] == ["s4"] and d["table_issues"] == []
    assert render.view(d)["ingredients"][2]["amount"] == "1/4 tsp (2.5 ml)"


def test_stated_metric_values_are_never_rounded():
    ing = {"qty": 1.25, "unit": "cup", "item": "cocoa", "amount": "stated", "metric": {"qty": 106, "unit": "g", "prov": "stated"}}
    assert render.amount(ing) == "1 1/4 cups (106 g)"
    assert render.amount({**ing, "metric": {"qty": 106, "unit": "g", "prov": "derived"}}) == "1 1/4 cups (105 g)"
    assert render.amount({"qty": 447, "unit": "g", "amount": "stated"}, system="metric") == "447 g"
