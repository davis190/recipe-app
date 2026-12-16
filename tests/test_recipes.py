"""Recipes across cookbooks: visibility, add/remove, owner-only delete, corrections with revision checks."""

import copy
import json
from pathlib import Path

import pytest

from recipeagent.domain import cookbooks, recipes, schema
from recipeagent.domain.errors import Conflict, Forbidden, Invalid, NotFound

FIX = Path(__file__).parent / "fixtures"
DOC = schema.normalize(json.loads((FIX / "brownie_draft.json").read_text())["recipes"][0],
                       (FIX / "brownie_source.txt").read_text())


def new_recipe(owner, cbid, url="https://example.test/b"):
    return recipes.create(owner, cbid, copy.deepcopy(DOC), {"kind": "url", "url": url, "platform": "web"})


@pytest.fixture
def world(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    shared = cookbooks.create(a, "Shared")["cbid"]
    cookbooks.share(a, shared, "bo@example.test", "editor")
    cookbooks.share(a, shared, "cy@example.test", "viewer")
    r = new_recipe(a, shared)
    return a, b, c, shared, r["rid"]


def test_visibility_follows_cookbook_membership(world, sign_in):
    _a, _b, c, _shared, rid = world
    out = sign_in("Out")
    assert recipes.get(c, rid)["role"] == "viewer"
    with pytest.raises(NotFound):
        recipes.get(out, rid)


def test_one_recipe_in_several_cookbooks(world):
    a, b, c, shared, rid = world
    bos = cookbooks.list_for(b["pid"])[0]["cbid"]                    # Bo's private cookbook
    recipes.add_to_cookbook(b, rid, bos)
    assert {x["cbid"] for x in recipes.get(b, rid)["cookbooks"]} == {shared, bos}
    with pytest.raises(Invalid):
        recipes.add_to_cookbook(b, rid, bos)
    with pytest.raises(NotFound):                                    # Cy can't add to a cookbook they can't see
        recipes.add_to_cookbook(c, rid, bos)
    # removing from one cookbook keeps it; removing from the last deletes it
    assert recipes.remove_from_cookbook(a, rid, shared) is False
    with pytest.raises(NotFound):
        recipes.get(c, rid)                                          # Cy only saw it through Shared
    assert recipes.get(b, rid)["rid"] == rid
    assert recipes.remove_from_cookbook(b, rid, bos) is True
    with pytest.raises(NotFound):
        recipes.get(b, rid)
    assert recipes.find_by_source(a, "https://example.test/b") == []


def test_only_owner_deletes_everywhere(world):
    a, b, _c, shared, rid = world
    with pytest.raises(Forbidden):
        recipes.delete(b, rid)
    recipes.delete(a, rid)
    with pytest.raises(NotFound):
        recipes.get(a, rid)
    assert recipes.list_in(a, shared) == []


def test_deleting_a_cookbook_unlinks_and_deletes_orphans(world):
    a, _b, _c, shared, rid = world
    keep = new_recipe(a, shared, url="https://example.test/keep")["rid"]
    recipes.add_to_cookbook(a, keep, cookbooks.list_for(a["pid"])[0]["cbid"])
    cookbooks.delete(a, shared)
    with pytest.raises(NotFound):
        recipes.get(a, rid)
    assert recipes.get(a, keep)["rid"] == keep


def test_corrections_by_editors_with_history_and_revision_check(world):
    a, b, c, shared, rid = world
    rev = recipes.get(b, rid)["version"]["revision"]
    v = recipes.correct(b, rid, {"field": "servings", "value": "9"}, rev)
    assert v["doc"]["servings"]["value"] == 9 and v["revision"] == rev + 1
    assert all(r["field"] != "servings" for r in v["doc"]["review"])
    assert v["history"][-1]["field"] == "servings" and v["history"][-1]["by"] == b["pid"]
    with pytest.raises(Conflict):
        recipes.correct(a, rid, {"field": "title", "value": "x"}, rev)                     # stale revision
    with pytest.raises(Forbidden):
        recipes.correct(c, rid, {"field": "title", "value": "x"}, rev + 1)                 # viewer
    v = recipes.correct(a, rid, {"field": "title", "value": "Best Brownies"}, rev + 1)
    assert recipes.list_in(a, shared)[0]["title"] == "Best Brownies"
    v = recipes.correct(a, rid, {"field": "ingredient.qty", "id": "i6", "value": 0.75}, v["revision"])
    flour = next(i for i in v["doc"]["ingredients"] if i["id"] == "i6")
    assert flour["qty"] == 0.75 and flour["metric"] == {"qty": 90.0, "unit": "g", "prov": "derived"}
    with pytest.raises(Invalid):
        recipes.correct(a, rid, {"field": "steps", "value": []}, v["revision"])
    with pytest.raises(Invalid):
        recipes.correct(a, rid, {"field": "servings", "value": "lots"}, v["revision"])
    n = len(v["doc"]["review"])
    v = recipes.correct(a, rid, {"field": "review.dismiss", "id": 0}, v["revision"])
    assert len(v["doc"]["review"]) == n - 1
