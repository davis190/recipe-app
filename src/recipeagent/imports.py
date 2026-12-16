"""Import jobs: a link or pasted text → structured recipe(s) saved in a cookbook (SPEC §6).

start() validates and queues (the web handler then invokes itself asynchronously with the job id); run() does
the work: resolve the source → extract (Claude, structured output) → normalize in code → save. Jobs live in the
events table for 30 days: pk JOB#<id>, sk META. Phase 3 adds photos, video and social links.
"""

from __future__ import annotations

import json
import logging
import time
from urllib.parse import urlsplit

from recipeagent import db, llm, usage
from recipeagent.domain import cookbooks, ids, recipes, schema
from recipeagent.domain.errors import Forbidden, Invalid, NotFound
from recipeagent.ingest import fetch, html

log = logging.getLogger()
MAX_TEXT = 50_000              # pasted text
MAX_PAGE_TEXT = 120_000        # page text when there's no structured recipe data
PAGE_TEXT_WITH_JSONLD = 60_000  # with JSON-LD, page text is supporting context; skipped (not cut) above this

SOCIAL = {"instagram.com": "instagram", "tiktok.com": "tiktok", "youtube.com": "youtube", "youtu.be": "youtube",
          "facebook.com": "facebook", "fb.watch": "facebook", "pinterest.com": "pinterest", "pin.it": "pinterest"}


def platform(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
    for domain, name in SOCIAL.items():
        if host == domain or host.endswith("." + domain):
            return name
    return "web"


def _job(job_id: str) -> dict:
    j = db.events().get(f"JOB#{job_id}", "META")
    if not j:
        raise NotFound("Import not found.")
    return j


def _save(j: dict) -> None:
    j["updated_at"] = ids.now()
    db.events().put(j)


def start(actor: dict, cbid: str, *, url: str | None = None, text: str | None = None, force: bool = False) -> dict:
    cookbooks.require(actor, cbid, "editor")
    url, text = (url or "").strip(), (text or "").strip()
    if bool(url) == bool(text):
        raise Invalid("Send a link or some text.")
    if url:
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        if not urlsplit(url).hostname:                    # the full SSRF check happens in run(), per hop
            raise Invalid("That doesn't look like a link.")
        if platform(url) != "web":
            raise Invalid(f"Importing from {platform(url).title()} arrives in the next update. For now, paste the "
                          "post's caption or the recipe text.")
        if not force and (dupes := recipes.find_by_source(actor, url)):
            return {"status": "duplicate", "existing": dupes}
    elif len(text) > MAX_TEXT:
        raise Invalid(f"That's too much text (max {MAX_TEXT:,} characters). Paste just the recipe.")
    usage.check_import(actor["pid"])
    job_id = ids.new_id("j")
    j = {"pk": f"JOB#{job_id}", "sk": "META", "id": job_id, "pid": actor["pid"], "cbid": cbid,
         "kind": "url" if url else "text", "url": url or None, "text": text or None, "status": "queued",
         "created_at": ids.now(), "ttl": int(time.time()) + 30 * 86400}
    _save(j)
    usage.record(actor["pid"], imports=1)
    return {"status": "queued", "job": public(j)}


def get(actor: dict, job_id: str) -> dict:
    j = _job(job_id)
    if j["pid"] != actor["pid"]:
        raise NotFound("Import not found.")
    return public(j)


def public(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "status", "cbid", "kind", "url", "error", "recipes", "created_at")}


def _source(j: dict) -> tuple[str, str, dict, dict | None]:
    """→ (prompt text, grounding text, source metadata, json-ld times or None)."""
    if j["kind"] == "text":
        return j["text"], j["text"], {"kind": "text", "platform": "text"}, None
    page = fetch.fetch(j["url"])
    parsed = html.parse(page.text)
    meta = {"kind": "url", "url": page.url, "platform": "web", "site": parsed["site"] or urlsplit(page.url).hostname,
            "page_title": parsed["title"] or None, "image": _https(parsed["image"])}
    head = f"Source URL: {page.url}\nPage title: {parsed['title']}\n"
    if parsed["recipes"]:
        r = parsed["recipes"][0] if len(parsed["recipes"]) == 1 else None
        structured = "\n\n".join(html.jsonld_as_text(x) for x in parsed["recipes"])
        meta["image"] = _https(parsed["recipes"][0]["image"]) or meta["image"]
        meta["author"] = parsed["recipes"][0]["author"] or parsed["author"]
        body = f"{head}\n<structured_recipe_data>\n{structured}\n</structured_recipe_data>\n"
        if len(parsed["text"]) <= PAGE_TEXT_WITH_JSONLD:
            body += f"\n<page_text>\n{parsed['text']}\n</page_text>\n"
        return body, structured + "\n" + parsed["text"], meta, (r["times"] if r else None)
    if not parsed["text"].strip():
        raise fetch.FetchError("That page has no readable text. Paste the recipe instead.")
    if len(parsed["text"]) > MAX_PAGE_TEXT:
        raise fetch.FetchError("That page is too long to read. Paste just the recipe text.")
    meta["author"] = parsed["author"]
    return f"{head}\n<page_text>\n{parsed['text']}\n</page_text>\n", parsed["text"], meta, None


def _https(u: str | None) -> str | None:
    return u if u and u.startswith("https://") and len(u) < 2000 else None


def run(job_id: str) -> dict:
    """Do the import. Never raises for user-facing failures: they're recorded on the job."""
    j = _job(job_id)
    if j["status"] not in ("queued",):
        return public(j)
    j["status"] = "running"
    _save(j)
    try:
        from recipeagent.domain import people

        actor = people.get(j["pid"])
        if not actor:
            raise Forbidden("Your account isn't active.")
        prompt_text, grounding, meta, jsonld_times = _source(j)
        res = llm.structured("extractor", llm.prompt("extract"),
                             [{"type": "text", "text": f"<source>\n{prompt_text}\n</source>"}], schema.EXTRACTION)
        usage.record(j["pid"], usd=res.cost_usd)
        drafts = res.data.get("recipes") or []
        if not drafts:
            raise Invalid(res.data.get("no_recipe_reason") or "I couldn't find a recipe there.")
        saved = []
        for d in drafts[:10]:
            doc = schema.normalize(d, grounding, jsonld_times=jsonld_times if len(drafts) == 1 else None)
            creator = d.get("creator") or {}
            source = {**meta, "creator": {"name": creator.get("name") or meta.get("author"),
                                          "handle": creator.get("handle") or None},
                      "imported_at": ids.now(), "model": res.model}
            source.pop("author", None)
            m = recipes.create(actor, j["cbid"], doc, source)
            saved.append({"rid": m["rid"], "title": m["title"], "review": len(doc["review"])})
        j |= {"status": "done", "recipes": saved, "model": res.model, "usd": round(res.cost_usd, 4)}
    except (fetch.FetchError, llm.ModelError) as e:
        j |= {"status": "failed", "error": str(e)}
    except Exception as e:  # domain errors carry safe messages; anything else is logged, not shown
        from recipeagent.domain.errors import DomainError

        if isinstance(e, DomainError):
            j |= {"status": "failed", "error": str(e)}
        else:
            log.exception("import failed")
            j |= {"status": "failed", "error": "Something went wrong reading that recipe."}
    _save(j)
    log.info(json.dumps({"event": "import", "job": job_id, "kind": j["kind"], "status": j["status"],
                         "recipes": len(j.get("recipes") or []), "model": j.get("model"), "usd": j.get("usd")}))
    return public(j)
