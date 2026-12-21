"""Import jobs: a link, pasted text, photos, a PDF or a video → structured recipe(s) in a cookbook (SPEC §6).

start() validates and queues; the web handler then invokes the import worker asynchronously with the job id;
run() does the work: build a Source → extract (Claude, structured output) → normalize in code → save, then
keep the source media with the recipe. Jobs live in the events table for 30 days: pk JOB#<id>, sk META.

Grounding: text, web pages and PDFs with a text layer are checked against the source text itself. Photos,
scanned PDFs and on-screen video text can only be checked against the model's own transcription, so those
recipes are marked `read_from` and the page asks the cook to double-check amounts.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from recipeagent import blobs, db, llm, usage
from recipeagent.domain import cookbooks, ids, recipes, schema
from recipeagent.domain.errors import DomainError, Forbidden, Invalid, NotFound
from recipeagent.ingest import fetch, html, media, pdf, social, transcribe, video

log = logging.getLogger()
MAX_TEXT = 50_000              # pasted text
MAX_PAGE_TEXT = 120_000        # page text when there's no structured recipe data
PAGE_TEXT_WITH_JSONLD = 60_000  # with JSON-LD, page text is supporting context; skipped (not cut) above this
MAX_PDF_BYTES = 15 * 1024 * 1024
STALE_RUNNING_S = 16 * 60      # longer than the worker's timeout: a job still "running" then has died

SOCIAL = {"instagram.com": "instagram", "tiktok.com": "tiktok", "youtube.com": "youtube", "youtu.be": "youtube",
          "facebook.com": "facebook", "fb.watch": "facebook", "pinterest.com": "pinterest", "pin.it": "pinterest"}


def platform(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
    for domain, name in SOCIAL.items():
        if host == domain or host.endswith("." + domain):
            return name
    return "web"


# ── jobs ─────────────────────────────────────────────────────────────────────

def _job(job_id: str) -> dict:
    j = db.events().get(f"JOB#{job_id}", "META")
    if not j:
        raise NotFound("Import not found.")
    return j


def _save(j: dict) -> None:
    j["updated_at"] = ids.now()
    db.events().put(j)


def start(actor: dict, cbid: str, *, url: str | None = None, text: str | None = None,
          uploads: list[str] | None = None, force: bool = False, notify: dict | None = None) -> dict:
    """Queue an import. `notify` = {"slack": {"team", "channel", "ts"}} posts the result in that thread."""
    cookbooks.require(actor, cbid, "editor")
    url, text, uploads = (url or "").strip(), (text or "").strip(), list(uploads or [])
    if sum(bool(x) for x in (url, text, uploads)) != 1:
        raise Invalid("Send a link, some text, or files.")
    kind = "text"
    if url:
        if not url.lower().startswith(("http://", "https://")):
            url = "https://" + url
        if not urlsplit(url).hostname:                    # the full SSRF check happens in run(), per hop
            raise Invalid("That doesn't look like a link.")
        kind = "url" if platform(url) == "web" else "social"
        if not force and (dupes := recipes.find_by_source(actor, url)):
            return {"status": "duplicate", "existing": dupes}
    elif uploads:
        kind = "files"
        media.verify(actor["pid"], uploads)
    elif len(text) > MAX_TEXT:
        raise Invalid(f"That's too much text (max {MAX_TEXT:,} characters). Paste just the recipe.")
    usage.check_import(actor["pid"])
    job_id = ids.new_id("j")
    j = {"pk": f"JOB#{job_id}", "sk": "META", "id": job_id, "pid": actor["pid"], "cbid": cbid, "kind": kind,
         "url": url or None, "text": text or None, "uploads": uploads or None, "status": "queued",
         "created_at": ids.now(), "ttl": int(time.time()) + 30 * 86400}
    if notify:
        j["notify"] = notify
    _save(j)
    usage.record(actor["pid"], imports=1)
    return {"status": "queued", "job": public(j)}


def dispatch(job_id: str) -> None:
    """Run the import in the import worker (async invoke), or inline locally and in tests."""
    from recipeagent.settings import get_settings

    if not get_settings().is_aws:
        run(job_id)
        return
    import boto3

    boto3.client("lambda").invoke(FunctionName=os.environ["IMPORT_WORKER"], InvocationType="Event",
                                  Payload=json.dumps({"import_job": job_id}).encode())


def get(actor: dict, job_id: str) -> dict:
    j = _job(job_id)
    if j["pid"] != actor["pid"]:
        raise NotFound("Import not found.")
    return public(j)


def public(j: dict) -> dict:
    out = {k: j.get(k) for k in ("id", "status", "cbid", "kind", "url", "error", "recipes", "created_at", "stage")}
    if j["status"] in ("queued", "running"):
        age = (datetime.now(UTC) - datetime.fromisoformat(j.get("updated_at") or j["created_at"])).total_seconds()
        if age > STALE_RUNNING_S:
            out |= {"status": "failed", "error": "That import stopped partway. Try again."}
    return out


# ── sources ──────────────────────────────────────────────────────────────────

@dataclass
class Source:
    content: list[dict]                 # blocks for the model
    grounding: str                      # text the extraction is checked against
    meta: dict                          # stored as recipe.source
    jsonld_times: dict | None = None
    ground_on_transcript: bool = False  # photos / scans / on-screen text: add the model's transcription
    keep: list[tuple[str, str]] = field(default_factory=list)   # (uploaded key, content type) to keep with recipe
    cover: bytes | None = None          # generated cover image (video frame)


def _b64(data: bytes) -> str:
    return base64.standard_b64encode(data).decode()


def _image_block(data: bytes, content_type: str) -> dict:
    data, content_type = _fit_image(data, content_type)
    return {"type": "image", "source": {"type": "base64", "media_type": content_type, "data": _b64(data)}}


def _fit_image(data: bytes, content_type: str) -> tuple[bytes, str]:
    """Downscale big photos (≤ 1800 px, JPEG) — the browser usually already did; GIFs become their first frame."""
    if len(data) <= 1_500_000 and content_type != "image/gif":
        return data, content_type
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((1800, 1800))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
    return buf.getvalue(), "image/jpeg"


def _https(u: str | None) -> str | None:
    return u if u and u.startswith("https://") and len(u) < 2000 else None


def _text_source(j: dict) -> Source:
    return Source([{"type": "text", "text": f"<source>\n{j['text']}\n</source>"}], j["text"],
                  {"kind": "text", "platform": "text"})


def _web_source(j: dict) -> Source:
    page = fetch.fetch(j["url"])
    parsed = html.parse(page.text)
    meta = {"kind": "url", "url": page.url, "platform": "web", "site": parsed["site"] or urlsplit(page.url).hostname,
            "page_title": parsed["title"] or None, "image": _https(parsed["image"]), "author": parsed["author"]}
    head = f"Source URL: {page.url}\nPage title: {parsed['title']}\n"
    if parsed["recipes"]:
        one = parsed["recipes"][0] if len(parsed["recipes"]) == 1 else None
        structured = "\n\n".join(html.jsonld_as_text(x) for x in parsed["recipes"])
        meta["image"] = _https(parsed["recipes"][0]["image"]) or meta["image"]
        meta["author"] = parsed["recipes"][0]["author"] or parsed["author"]
        body = f"{head}\n<structured_recipe_data>\n{structured}\n</structured_recipe_data>\n"
        if len(parsed["text"]) <= PAGE_TEXT_WITH_JSONLD:
            body += f"\n<page_text>\n{parsed['text']}\n</page_text>\n"
        return Source([{"type": "text", "text": f"<source>\n{body}\n</source>"}], structured + "\n" + parsed["text"],
                      meta, one["times"] if one else None)
    if not parsed["text"].strip():
        raise fetch.FetchError("That page has no readable text. Paste the recipe, or upload a PDF of the page.")
    if len(parsed["text"]) > MAX_PAGE_TEXT:
        raise fetch.FetchError("That page is too long to read. Paste just the recipe text, or upload a PDF.")
    body = f"{head}\n<page_text>\n{parsed['text']}\n</page_text>\n"
    return Source([{"type": "text", "text": f"<source>\n{body}\n</source>"}], parsed["text"], meta)


def _files_source(j: dict) -> Source:
    batch, items = media.verify(j["pid"], j["uploads"])
    if batch == "images":
        blocks = []
        for n, it in enumerate(items, 1):
            data, _ = blobs.get(it["key"])
            blocks += [{"type": "text", "text": f"Photo {n} of {len(items)}:"}, _image_block(data, it["type"])]
        intro = ("The source is the photos below, in the order they were sent. Treat them as pages of one recipe "
                 "unless they clearly show separate recipes. Read the text exactly as written, including handwriting; "
                 "where a word or number is unreadable, leave it out and say so in `questions`.")
        return Source([{"type": "text", "text": intro}, *blocks], "", {"kind": "photo", "platform": "photo"},
                      ground_on_transcript=True, keep=[(i["key"], i["type"]) for i in items])
    it = items[0]
    if batch == "pdf":
        if it["size"] > MAX_PDF_BYTES:
            raise Invalid("That PDF is too large to read (max 15 MB). Print just the recipe pages.")
        data, _ = blobs.get(it["key"])
        pages, text = pdf.read(data)
        has_text = len(text.strip()) > 200
        intro = ("The source is the PDF below (often a recipe web page printed to PDF: ignore ads, comments, "
                 "navigation and related recipes). Columns may be laid out side by side.")
        doc = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": _b64(data)}}
        return Source([{"type": "text", "text": intro}, doc], text, {"kind": "pdf", "platform": "pdf", "pages": pages},
                      ground_on_transcript=not has_text, keep=[(it["key"], it["type"])])
    # video upload
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "video")
        blobs.download_to(it["key"], path)
        return _video_source(path, it["key"], j, caption="", meta={"kind": "video", "platform": "video"},
                             keep=[(it["key"], it["type"])])


def _social_source(j: dict) -> Source:
    p = platform(j["url"])
    with tempfile.TemporaryDirectory() as tmp:
        try:
            post = social.fetch(j["url"], p, tmp)
        except social.Unavailable as e:
            raise Invalid(str(e)) from None
        meta = {"kind": "social", "url": post.url, "platform": p, "site": p.title(), "posted_at": post.posted_at,
                "image": _https(post.thumbnail), "author": post.creator_name, "handle": post.creator_handle}
        caption = "\n".join(x for x in (post.title, post.caption) if x)
        if not post.video_path:
            if len(caption) < 40:
                raise Invalid(social._why(p))
            text = f"Post by {post.creator_name or post.creator_handle or 'unknown'} on {p.title()}.\n\n{caption}"
            return Source([{"type": "text", "text": f"<source>\n<caption>\n{text}\n</caption>\n</source>"}],
                          caption, meta)
        key = f"uploads/{j['pid']}/{j['id']}.mp4"
        blobs.upload_from(post.video_path, key, "video/mp4")
        return _video_source(post.video_path, key, j, caption=caption, meta=meta, keep=[(key, "video/mp4")])


def _video_source(path: str, key: str, j: dict, *, caption: str, meta: dict, keep: list) -> Source:
    seconds = video.check(path)
    stills = video.frames(path, seconds)
    _stage(j, "transcribing")
    speech = transcribe.transcribe(key, f"recipeagent-{j['id']}")
    _stage(j, "reading")
    parts = []
    if caption:
        parts.append(f"<caption>\n{caption}\n</caption>")
    parts.append(f"<speech_transcript>\n{speech or '(no speech)'}\n</speech_transcript>")
    intro = ("The source is a recipe video: the post caption (if any), an automatic transcript of what's said "
             f"(it can mishear words), and {len(stills)} still frames spread through the {int(seconds)}-second video "
             "for on-screen text and what's shown. Prefer amounts written in the caption or on screen over spoken "
             "ones when they differ. Only add a `questions` entry when the amounts or ingredients really differ, "
             "not when the same thing is just worded differently (\"a quarter teaspoon\" is 1/4 tsp). In "
             "`transcript`, copy the recipe text that appears on screen.")
    blocks = [{"type": "text", "text": intro}, {"type": "text", "text": "<source>\n" + "\n".join(parts) + "\n</source>"}]
    for n, f in enumerate(stills, 1):
        blocks += [{"type": "text", "text": f"Frame {n} (~{int(seconds * n / (len(stills) + 1))} s):"},
                   _image_block(f, "image/jpeg")]
    meta |= {"duration_s": int(seconds), "has_speech": bool(speech)}
    return Source(blocks, f"{caption}\n{speech}", meta, ground_on_transcript=True, keep=keep,
                  cover=stills[len(stills) // 2] if stills else None)


def _stage(j: dict, stage: str) -> None:
    j["stage"] = stage
    _save(j)


# ── run ─────────────────────────────────────────────────────────────────────

def run(job_id: str) -> dict:
    """Do the import. Never raises for user-facing failures: they're recorded on the job."""
    j = _job(job_id)
    if j["status"] != "queued":
        return public(j)
    j["status"] = "running"
    _stage(j, "fetching")
    try:
        from recipeagent.domain import people

        actor = people.get(j["pid"])
        if not actor:
            raise Forbidden("Your account isn't active.")
        build = {"text": _text_source, "url": _web_source, "files": _files_source, "social": _social_source}[j["kind"]]
        src = build(j)
        _stage(j, "reading")
        res = llm.structured("extractor", llm.prompt("extract"), src.content, schema.EXTRACTION, pid=j["pid"])
        usage.record(j["pid"], usd=res.cost_usd)
        drafts = res.data.get("recipes") or []
        if not drafts:
            raise Invalid(res.data.get("no_recipe_reason") or "I couldn't find a recipe there.")
        grounding = src.grounding
        if src.ground_on_transcript:
            grounding += "\n" + (res.data.get("transcript") or "")
        saved = [_save_recipe(actor, j, d, src, grounding, res, len(drafts)) for d in drafts[:10]]
        _stage(j, "tagging")
        for r in saved:
            _organize(actor, j["cbid"], r)
        j |= {"status": "done", "recipes": saved, "model": res.model, "usd": round(res.cost_usd, 4)}
    except (fetch.FetchError, llm.ModelError, DomainError) as e:
        j |= {"status": "failed", "error": str(e)}
    except Exception:
        log.exception("import failed")
        j |= {"status": "failed", "error": "Something went wrong reading that recipe."}
    j.pop("stage", None)
    _save(j)
    log.info(json.dumps({"event": "import", "job": job_id, "kind": j["kind"], "status": j["status"],
                         "recipes": len(j.get("recipes") or []), "model": j.get("model"), "usd": j.get("usd")}))
    if (j.get("notify") or {}).get("slack"):
        try:
            from recipeagent.slack import notify

            notify.import_finished(j)
        except Exception:
            log.exception("slack notify failed")       # the import itself succeeded or failed already
    return public(j)


def _organize(actor: dict, cbid: str, r: dict) -> None:
    """After saving: tags for the cookbook, and a note if it looks like a recipe the person already has."""
    from recipeagent.domain import search, tags

    try:
        r["tags"] = len(tags.autotag(r["rid"], cbid, actor["pid"]))
        m = db.data().get(f"RECIPE#{r['rid']}", "META")
        if similar := search.find_similar(actor, m["title"], m.get("fp") or [], r["rid"]):
            recipes.set_similar(r["rid"], similar)
            r["similar"] = similar
    except Exception:
        log.exception("organize failed")          # the recipe is saved either way


def _save_recipe(actor: dict, j: dict, d: dict, src: Source, grounding: str, res: llm.Result, n: int) -> dict:
    doc = schema.normalize(d, grounding, jsonld_times=src.jsonld_times if n == 1 else None)
    if src.ground_on_transcript:
        doc["read_from"] = src.meta["kind"]
    creator = d.get("creator") or {}
    source = {**src.meta, "creator": {"name": creator.get("name") or src.meta.get("author"),
                                      "handle": creator.get("handle") or src.meta.get("handle")},
              "imported_at": ids.now(), "model": res.model}
    source.pop("author", None)
    source.pop("handle", None)
    m = recipes.create(actor, j["cbid"], doc, source)
    keys = []
    for i, (key, ctype) in enumerate(src.keep, 1):
        dst = f"media/{m['rid']}/{i}.{media.TYPES[ctype][1]}"
        blobs.copy(key, dst)
        keys.append({"key": dst, "type": ctype})
    cover = None
    if src.cover:
        cover = f"media/{m['rid']}/cover.jpg"
        blobs.put(cover, src.cover, "image/jpeg")
    elif keys and keys[0]["type"].startswith("image/"):
        cover = keys[0]["key"]
    if keys or cover:
        recipes.attach_media(m["rid"], keys, cover)
    return {"rid": m["rid"], "title": m["title"], "review": len(doc["review"])}
