"""Import pipeline with a fake model: text and URL sources, JSON-LD, SSRF guard, limits, duplicates."""

import json
import socket
from pathlib import Path

import pytest

from recipeagent import imports, llm, usage
from recipeagent.domain import cookbooks, recipes
from recipeagent.domain.errors import Invalid, NotFound
from recipeagent.ingest import fetch, html

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    calls = []

    def fake(role, system, content):
        calls.append((role, system, content))
        return json.loads(json.dumps(DRAFT))

    monkeypatch.setattr(llm, "FAKE", fake)
    return calls


def my_cookbook(p):
    return cookbooks.list_for(p["pid"])[0]["cbid"]


def test_text_import_saves_recipe_in_cookbook(sign_in, fake_model):
    a = sign_in("Alex")
    cb = my_cookbook(a)
    out = imports.start(a, cb, text=SOURCE)
    assert out["status"] == "queued"
    done = imports.run(out["job"]["id"])
    assert done["status"] == "done" and done["recipes"][0]["title"] == "Espresso Brownies"
    rid = done["recipes"][0]["rid"]
    assert [r["rid"] for r in recipes.list_in(a, cb)] == [rid]
    r = recipes.get(a, rid)
    assert r["is_owner"] and r["doc"]["ingredients"][0]["text"] == "4 oz (115 g) unsalted butter"
    role, system, content = fake_model[0]
    assert role == "extractor" and "Faithfulness" in system and SOURCE in content[0]["text"]
    assert imports.run(out["job"]["id"])["status"] == "done"            # idempotent re-run


def test_no_recipe_found_fails_job_with_reason(sign_in, monkeypatch):
    monkeypatch.setattr(llm, "FAKE", lambda *a: {"recipes": [], "no_recipe_reason": "This is a grocery list."})
    a = sign_in("Alex")
    job = imports.start(a, my_cookbook(a), text="eggs, milk")["job"]
    out = imports.run(job["id"])
    assert out["status"] == "failed" and out["error"] == "This is a grocery list."


def test_model_errors_are_recorded_not_raised(sign_in, monkeypatch):
    def boom(*a):
        raise llm.ModelError("No recipe model is available to this account yet.")
    monkeypatch.setattr(llm, "FAKE", boom)
    a = sign_in("Alex")
    out = imports.run(imports.start(a, my_cookbook(a), text="x")["job"]["id"])
    assert out["status"] == "failed" and "model" in out["error"]


def test_only_editors_import_and_only_the_starter_sees_the_job(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    cb = cookbooks.create(a, "Shared")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "viewer")
    with pytest.raises(Exception, match="editor"):
        imports.start(b, cb, text=SOURCE)
    job = imports.start(a, cb, text=SOURCE)["job"]
    with pytest.raises(NotFound):
        imports.get(b, job["id"])


def test_input_validation(sign_in):
    a = sign_in("Alex")
    cb = my_cookbook(a)
    with pytest.raises(Invalid):
        imports.start(a, cb)
    assert imports.start(a, cb, url="https://www.instagram.com/p/abc/")["job"]["kind"] == "social"
    with pytest.raises(Invalid):
        imports.start(a, cb, url="https://example.test/x", text="both")
    with pytest.raises(Invalid, match="too much"):
        imports.start(a, cb, text="x" * 60_000)


def test_daily_import_limit(sign_in):
    a = sign_in("Alex")
    usage.record(a["pid"], imports=usage.IMPORTS_PER_DAY)
    with pytest.raises(usage.LimitReached):
        imports.start(a, my_cookbook(a), text=SOURCE)


def test_spend_cap(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    usage.record(a["pid"], usd=usage.GLOBAL_USD_PER_DAY)
    with pytest.raises(usage.LimitReached, match="spending"):
        imports.start(b, my_cookbook(b), text=SOURCE)                     # global cap applies to everyone


PAGE = """<html><head><title>Brownies | Site</title>
<meta property="og:site_name" content="Test Kitchen"><meta property="og:image" content="https://img.example.test/b.jpg">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"WebPage"},
 {"@type":["Recipe"],"name":"Espresso Brownies","author":{"@type":"Person","name":"Pat Baker"},
  "recipeYield":["9","9 squares"],"prepTime":"PT15M","cookTime":"PT35M","totalTime":"PT50M",
  "recipeIngredient":["4 oz (115 g) unsalted butter","1 cup (200 g) sugar"],
  "recipeInstructions":[{"@type":"HowToSection","name":"Batter","itemListElement":[{"@type":"HowToStep","text":"Melt the butter."}]},
   {"@type":"HowToStep","text":"Bake."}],
  "image":{"@type":"ImageObject","url":"https://img.example.test/ld.jpg"}}]}</script>
<style>.x{}</style></head><body><nav>Home</nav><h1>Espresso Brownies</h1><p>My grandma's recipe.</p>
<script>alert(1)</script></body></html>"""


def test_html_parse_finds_jsonld_in_graph_and_readable_text():
    p = html.parse(PAGE)
    r = p["recipes"][0]
    assert r["name"] == "Espresso Brownies" and r["author"] == "Pat Baker" and r["yield"] == "9, 9 squares"
    assert r["times"] == {"prep": 15, "cook": 35, "total": 50}
    assert r["instructions"] == ["[Batter]", "Melt the butter.", "Bake."]
    assert r["image"] == "https://img.example.test/ld.jpg"
    assert p["site"] == "Test Kitchen" and "grandma" in p["text"]
    assert "alert" not in p["text"] and "Home" not in p["text"]
    assert "1 cup (200 g) sugar" in html.jsonld_as_text(r)


def test_url_import_uses_jsonld_and_page_metadata(sign_in, monkeypatch, fake_model):
    monkeypatch.setattr(fetch, "fetch", lambda url: fetch.Page(url, 200, "text/html; charset=utf-8", PAGE.encode()))
    a = sign_in("Alex")
    cb = my_cookbook(a)
    out = imports.run(imports.start(a, cb, url="example.test/brownies")["job"]["id"])
    assert out["status"] == "done"
    r = recipes.get(a, out["recipes"][0]["rid"])
    src = r["meta"]["source"]
    assert src["url"] == "https://example.test/brownies" and src["site"] == "Test Kitchen"
    assert src["creator"]["name"] == "Pat Baker" and src["image"] == "https://img.example.test/ld.jpg"
    assert r["doc"]["times"]["total"] == {"min": 50, "max": None, "prov": "stated",
                                          "evidence": "recipe data on the page"}
    assert "<structured_recipe_data>" in fake_model[0][2][0]["text"]
    # same URL again → duplicate unless forced
    dup = imports.start(a, cb, url="https://www.example.test/brownies/")
    assert dup["status"] == "duplicate" and dup["existing"][0]["rid"] == r["rid"]
    assert imports.start(a, cb, url="https://example.test/brownies", force=True)["status"] == "queued"


def fake_dns(ip):
    return lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "100.64.0.1"])
def test_ssrf_guard_blocks_private_addresses(ip):
    with pytest.raises(fetch.FetchError):
        fetch.check_url("https://evil.example.test/", resolve=lambda h, p, proto=0: [(0, 0, 0, "", (ip, p))])


def test_ssrf_guard_allows_public_and_rejects_odd_urls():
    assert fetch.check_url("https://example.test/x", resolve=fake_dns("93.184.216.34"))
    for bad in ("file:///etc/passwd", "ftp://example.test/", "https://example.test:8443/", "https://u:p@example.test/"):
        with pytest.raises(fetch.FetchError):
            fetch.check_url(bad, resolve=fake_dns("93.184.216.34"))


def test_redirects_are_rechecked(monkeypatch):
    import urllib.error

    class Opener:
        def open(self, req, timeout):
            raise urllib.error.HTTPError(req.full_url, 302, "Found", {"Location": "http://internal.example.test/"}, None)

    def dns(host, port, proto=0):
        return [(0, 0, 0, "", ("10.1.2.3" if host.startswith("internal") else "93.184.216.34", port))]

    with pytest.raises(fetch.FetchError, match="not allowed"):
        fetch.fetch("https://public.example.test/", resolve=dns, opener=Opener())
