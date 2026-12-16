"""Units math and the tabular layout (the reference brownie image is the golden case)."""

from recipeagent.domain import table, units


def test_kitchen_fractions():
    assert [units.fmt_us(x) for x in (0.25, 0.5, 1 / 3, 1.5, 2, 0.66, 1.99, 0.125, 0.03)] == [
        "1/4", "1/2", "1/3", "1 1/2", "2", "2/3", "2", "1/8", "0.03"]


def test_unit_aliases_and_conversions():
    assert units.unit("Tbsp.").key == "tbsp" and units.unit("T").key == "tbsp" and units.unit("t").key == "tsp"
    assert units.unit("cloves") == units.Unit("cloves", "other")
    assert round(units.to_ml(1, units.unit("cup"))) == 237
    assert round(units.to_g(4, units.unit("oz"))) == 113
    assert round(units.to_g(1, units.unit("cup"), "all-purpose flour")) == 120
    assert units.to_g(1, units.unit("cup"), "mystery paste") is None          # never guessed
    assert units.fmt_metric(236.6, "ml") == "235 ml" and units.fmt_metric(1250, "g") == "1.25 kg"


def test_temperatures_and_durations():
    assert units.f_to_c(350) == 175 and units.c_to_f(180) == 355 and units.f_to_c(425) == 220
    assert units.iso_minutes("PT1H30M") == 90 and units.iso_minutes("PT0S") is None and units.iso_minutes("x") is None
    assert units.fmt_minutes(30, 40) == "30 to 40 min" and units.fmt_minutes(90) == "1 hr 30 min"


BROWNIE = {
    "ingredients": [{"id": f"i{n}"} for n in range(1, 10)],
    "steps": [
        {"id": "p1", "kind": "prep", "action": "Butter and flour an 8x8-in pan", "inputs": []},
        {"id": "p2", "kind": "prep", "action": "Preheat oven", "inputs": []},
        {"id": "s1", "action": "melt", "inputs": ["i1"]},
        {"id": "s2", "action": "mix", "inputs": ["s1", "i2", "i3", "i4"]},
        {"id": "s3", "action": "mix", "inputs": ["s2", "i5"]},
        {"id": "s4", "action": "fold in", "inputs": ["s3", "i6", "i7", "i8", "i9"]},
        {"id": "s5", "action": "bake", "inputs": ["s4"]},
    ],
}


def cell(t, kind, id_=None, **where):
    return [c for c in t["cells"] if c["kind"] == kind and (id_ is None or c["id"] == id_)
            and all(c[k] == v for k, v in where.items())]


def test_brownie_matches_reference_image():
    t = table.layout(BROWNIE)
    assert t["issues"] == [] and t["prefer"] == "table" and table.coverage_ok(t)
    assert t["prep"] == ["p1", "p2"] and t["rows"] == [f"i{n}" for n in range(1, 10)] and t["ncols"] == 6
    assert cell(t, "step", "s1", row=0, rowspan=1, col=1)          # melt: butter only
    assert cell(t, "step", "s2", row=0, rowspan=4, col=2)          # mix: butter..espresso
    assert cell(t, "step", "s3", row=0, rowspan=5, col=3)          # mix: + eggs
    assert cell(t, "step", "s4", row=0, rowspan=9, col=4)          # fold in: everything
    assert cell(t, "step", "s5", row=0, rowspan=9, col=5)          # bake
    assert cell(t, "filler", row=1, rowspan=3, col=1, colspan=1)   # sugar/vanilla/espresso skip "melt"
    assert cell(t, "filler", row=4, rowspan=1, col=1, colspan=2)   # eggs skip melt + mix
    assert cell(t, "filler", row=5, rowspan=4, col=1, colspan=3)   # dry ingredients skip three columns


def test_two_components_and_steps_listed_after_ingredients():
    r = {"ingredients": [{"id": x} for x in ("a", "b", "c", "d", "e")],
         "steps": [{"id": "cake", "action": "mix", "inputs": ["a", "b"]},
                   {"id": "bake", "action": "bake", "inputs": ["cake"]},
                   {"id": "frost", "action": "whip", "inputs": ["c", "d"]},
                   {"id": "top", "action": "frost", "inputs": ["e", "bake", "frost"]}]}
    t = table.layout(r)
    assert t["issues"] == [] and table.coverage_ok(t)
    assert t["rows"] == ["a", "b", "c", "d", "e"]            # step inputs first, then loose ingredients
    assert cell(t, "step", "top", row=0, rowspan=5, col=3)


def test_forest_without_join_fills_trailing_space():
    r = {"ingredients": [{"id": x} for x in ("a", "b", "c")],
         "steps": [{"id": "s1", "action": "mix", "inputs": ["a"]}, {"id": "s2", "action": "bake", "inputs": ["s1"]},
                   {"id": "s3", "action": "whisk", "inputs": ["b", "c"]}]}
    t = table.layout(r)
    assert table.coverage_ok(t) and cell(t, "filler", row=1, rowspan=2, col=2, colspan=1)


def test_invalid_graphs_fall_back_to_list_with_reasons():
    t = table.layout({"ingredients": [{"id": "a"}, {"id": "b"}],
                      "steps": [{"id": "s1", "action": "mix", "inputs": ["a"]}]})
    assert t["prefer"] == "list" and "not used" in t["issues"][0]
    t = table.layout({"ingredients": [{"id": "a"}],
                      "steps": [{"id": "s1", "action": "x", "inputs": ["a"]}, {"id": "s2", "action": "y", "inputs": ["a"]}]})
    assert "more than one step" in t["issues"][0]
    t = table.layout({"ingredients": [{"id": "a"}],
                      "steps": [{"id": "s1", "action": "x", "inputs": ["a", "s2"]}, {"id": "s2", "action": "y", "inputs": ["s1"]}]})
    assert t["prefer"] == "list" and t["issues"]


def test_very_deep_recipes_prefer_list():
    ings = [{"id": f"i{n}"} for n in range(12)]
    steps = [{"id": "s0", "action": "a", "inputs": ["i0"]}]
    steps += [{"id": f"s{n}", "action": "add", "inputs": [f"s{n - 1}", f"i{n}"]} for n in range(1, 12)]
    t = table.layout({"ingredients": ings, "steps": steps})
    assert t["prefer"] == "list" and table.coverage_ok(t)
