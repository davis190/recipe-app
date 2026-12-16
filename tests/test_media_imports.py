"""Photo, PDF, video and social imports with fakes for the model, ffmpeg, Transcribe and yt-dlp."""

import json
from pathlib import Path

import pytest

from recipeagent import blobs, imports, llm
from recipeagent.domain import cookbooks, recipes
from recipeagent.domain.errors import Invalid
from recipeagent.ingest import media, social, transcribe, video

FIX = Path(__file__).parent / "fixtures"
SOURCE = (FIX / "brownie_source.txt").read_text()
DRAFT = json.loads((FIX / "brownie_draft.json").read_text())
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200


def text_pdf(lines: list[str]) -> bytes:
    """A minimal one-page PDF with a real text layer."""
    content = "BT /F1 11 Tf 40 750 Td 14 TL " + " ".join(f"({x}) '" for x in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{x:010d} 00000 n \n" for x in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return out.encode("latin-1")


@pytest.fixture
def model(monkeypatch):
    seen = {}

    def fake(role, system, content):
        seen["content"] = content
        out = json.loads(json.dumps(DRAFT))
        out["transcript"] = seen.get("transcript", "")
        return out

    monkeypatch.setattr(llm, "FAKE", fake)
    return seen


def upload(pid, data, ctype):
    slot = media.presign(pid, [{"name": "f", "type": ctype, "size": len(data)}])[0]
    blobs.put(slot["key"], data, ctype)
    return slot["key"]


def cb_of(p):
    return cookbooks.list_for(p["pid"])[0]["cbid"]


def test_upload_plan_rules(sign_in):
    a = sign_in("Alex")
    ok = media.presign(a["pid"], [{"name": "a.jpg", "type": "image/jpeg", "size": 1000}] * 3)
    assert len(ok) == 3 and all(x["key"].startswith(f"uploads/{a['pid']}/") for x in ok)
    for bad in ([], [{"type": "text/html", "size": 10}], [{"type": "image/jpeg", "size": 10**9}],
                [{"type": "image/jpeg", "size": 9}] * 11,
                [{"type": "application/pdf", "size": 9}, {"type": "image/jpeg", "size": 9}]):
        with pytest.raises(Invalid):
            media.presign(a["pid"], bad)


def test_uploads_must_be_yours_and_really_that_type(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    key = upload(a["pid"], JPEG, "image/jpeg")
    with pytest.raises(Invalid, match="belong"):
        imports.start(b, cb_of(b), uploads=[key])
    fake = upload(a["pid"], b"<html>not a photo", "image/jpeg")
    with pytest.raises(Invalid, match="isn't a photo"):
        imports.start(a, cb_of(a), uploads=[fake])
    with pytest.raises(Invalid, match="didn't finish"):
        imports.start(a, cb_of(a), uploads=[f"uploads/{a['pid']}/missing.jpg"])


def test_photo_import_grounds_on_transcript_and_keeps_photos(sign_in, model):
    a = sign_in("Alex")
    keys = [upload(a["pid"], JPEG, "image/jpeg") for _ in range(2)]
    model["transcript"] = SOURCE
    job = imports.start(a, cb_of(a), uploads=keys)["job"]
    out = imports.run(job["id"])
    assert out["status"] == "done"
    blocks = model["content"]
    assert sum(b["type"] == "image" for b in blocks) == 2 and "pages of one recipe" in blocks[0]["text"]
    r = recipes.get(a, out["recipes"][0]["rid"])
    assert r["doc"]["read_from"] == "photo" and r["meta"]["source"]["kind"] == "photo"
    assert all(i["prov"] == "stated" for i in r["doc"]["ingredients"])         # matched the transcript
    assert len(r["meta"]["media"]) == 2 and r["meta"]["image"].endswith("/1.jpg")
    recipes.delete(a, r["rid"])
    assert blobs.head(f"media/{r['rid']}/1.jpg") is None                       # media goes with the recipe


def test_photo_without_transcript_is_flagged_not_trusted(sign_in, model):
    a = sign_in("Alex")
    out = imports.run(imports.start(a, cb_of(a), uploads=[upload(a["pid"], JPEG, "image/jpeg")])["job"]["id"])
    r = recipes.get(a, out["recipes"][0]["rid"])
    assert all(i["prov"] == "unverified" for i in r["doc"]["ingredients"])


def test_pdf_of_a_website_uses_text_layer_for_grounding(sign_in, model):
    a = sign_in("Alex")
    data = text_pdf([x.replace("(", "[").replace(")", "]") for x in SOURCE.splitlines() if x.strip()])
    key = upload(a["pid"], data, "application/pdf")
    out = imports.run(imports.start(a, cb_of(a), uploads=[key])["job"]["id"])
    assert out["status"] == "done", out
    assert any(b["type"] == "document" for b in model["content"])
    r = recipes.get(a, out["recipes"][0]["rid"])
    assert "read_from" not in r["doc"]                                          # real text layer
    assert r["meta"]["source"] == r["meta"]["source"] | {"kind": "pdf", "pages": 1}
    assert sum(i["prov"] == "stated" for i in r["doc"]["ingredients"]) >= 7     # bracketed metric differs


def test_unreadable_pdf_fails_cleanly(sign_in, model):
    a = sign_in("Alex")
    key = upload(a["pid"], b"%PDF-1.4 garbage", "application/pdf")
    out = imports.run(imports.start(a, cb_of(a), uploads=[key])["job"]["id"])
    assert out["status"] == "failed" and "PDF" in out["error"]


@pytest.fixture
def fake_video(monkeypatch):
    monkeypatch.setattr(video, "check", lambda path: 42.0)
    monkeypatch.setattr(video, "frames", lambda path, s: [JPEG, JPEG, JPEG])
    monkeypatch.setattr(transcribe, "FAKE", lambda key: "melt four ounces of butter then add a cup of sugar")


def test_video_upload_uses_speech_frames_and_cover(sign_in, model, fake_video):
    a = sign_in("Alex")
    model["transcript"] = SOURCE
    out = imports.run(imports.start(a, cb_of(a), uploads=[upload(a["pid"], MP4, "video/mp4")])["job"]["id"])
    assert out["status"] == "done", out
    text = "\n".join(b.get("text", "") for b in model["content"])
    assert "melt four ounces" in text and "3 still frames" in text
    assert sum(b["type"] == "image" for b in model["content"]) == 3
    r = recipes.get(a, out["recipes"][0]["rid"])
    assert r["meta"]["source"]["duration_s"] == 42 and r["meta"]["image"].endswith("/cover.jpg")
    assert r["meta"]["media"][0]["type"] == "video/mp4"


def test_social_link_with_video(sign_in, model, fake_video, monkeypatch):
    def fake_fetch(url, tmp):
        path = f"{tmp}/video.mp4"
        Path(path).write_bytes(MP4)
        return social.Post(url=url, platform="tiktok", caption="Espresso brownies! recipe below", creator_name="Pat",
                           creator_handle="@patbakes", posted_at="2026-12-01", video_path=path)
    monkeypatch.setattr(social, "FAKE", fake_fetch)
    a = sign_in("Alex")
    model["transcript"] = SOURCE
    out = imports.run(imports.start(a, cb_of(a), url="https://www.tiktok.com/@patbakes/video/1")["job"]["id"])
    assert out["status"] == "done", out
    src = recipes.get(a, out["recipes"][0]["rid"])["meta"]["source"]
    assert src["platform"] == "tiktok" and src["posted_at"] == "2026-12-01"
    assert src["creator"] == {"name": "Pat", "handle": "@patbakes"}            # from the post when the model has none


def test_social_link_caption_only_and_unavailable(sign_in, model, monkeypatch):
    a = sign_in("Alex")
    monkeypatch.setattr(social, "FAKE", lambda url, tmp: social.Post(url=url, platform="instagram", caption=SOURCE))
    out = imports.run(imports.start(a, cb_of(a), url="https://instagram.com/p/x")["job"]["id"])
    assert out["status"] == "done" and "<caption>" in model["content"][0]["text"]

    def blocked(url, tmp):
        raise social.Unavailable(social._why("instagram"))
    monkeypatch.setattr(social, "FAKE", blocked)
    out = imports.run(imports.start(a, cb_of(a), url="https://instagram.com/p/y", force=True)["job"]["id"])
    assert out["status"] == "failed" and "screen recording" in out["error"]


def test_stale_running_job_reports_failed(sign_in):
    from recipeagent import db

    a = sign_in("Alex")
    job = imports.start(a, cb_of(a), text=SOURCE)["job"]
    j = db.events().get(f"JOB#{job['id']}", "META")
    db.events().put(j | {"status": "running", "updated_at": "2026-01-01T00:00:00+00:00"})
    assert imports.get(a, job["id"])["status"] == "failed"
