"""Recipe card downloads (card.py, shares.card_for / public_card): PNG and PDF, who may get one, what's on it."""

import base64
import io
import json

import pytest
from PIL import Image
from pypdf import PdfReader

from recipeagent import blobs, card, db
from recipeagent.domain import cookbooks, ratings, render, shares
from recipeagent.domain.errors import NotFound
from recipeagent.handlers import web_api
from tests.test_extras import _ev, add, base_doc

SRC = {"url": "https://example.test/b", "site": "example.test", "creator": {"name": "Chef Jo"}}


def _jpeg(w=800, h=600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 140, 90)).save(buf, "JPEG")
    return buf.getvalue()


def test_png_and_pdf_render_in_both_layouts():
    v = render.view(base_doc())
    for layout in ("table", "list", None):
        png = card.render(v, SRC, "png", photo=_jpeg(), layout=layout)
        im = Image.open(io.BytesIO(png))
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and im.width >= card.CARD_W
        pdf = PdfReader(io.BytesIO(card.render(v, SRC, "pdf", layout=layout)))
        box = pdf.pages[0].mediabox
        assert round(float(box.width)) == 612 and round(float(box.height)) == 792      # US Letter
        assert pdf.metadata.title == "Espresso Brownies"
    with pytest.raises(ValueError):
        card.render(v, SRC, "gif")


def test_long_recipe_pdf_breaks_onto_pages_and_bad_photo_is_skipped():
    doc = base_doc()
    doc["instructions"] = [f"Step {n}: stir the pot slowly and keep stirring for a good long while." for n in range(90)]
    v = render.view(doc)
    pdf = PdfReader(io.BytesIO(card.render(v, SRC, "pdf", photo=b"not an image", layout="list")))
    assert 2 <= len(pdf.pages) <= card.MAX_PAGES


def test_table_png_for_slack_and_filenames():
    assert card.table_png(render.view(base_doc()))[:4] == b"\x89PNG"
    assert card.filename("Mom's Chili 🌶️ (best!)", "pdf") == "mom-s-chili-best.pdf"
    assert card.filename("🌶️", "png") == "recipe.png"


def test_card_data_is_the_public_view_only(sign_in):
    a, b = sign_in("Alex"), sign_in("Bo")
    rid = add(a)
    ratings.rate(a, rid, a["pid"], "awesome")
    parts = shares.card_for(a, rid)
    assert set(parts) == {"title", "doc", "source", "photo"}
    assert set(parts["source"]) == {"kind", "url", "site", "platform", "creator", "posted_at"}
    blob = json.dumps({k: parts[k] for k in ("title", "doc", "source")})
    for secret in ("Alex", "awesome", a["pid"], "alex@example.test"):
        assert secret not in blob
    with pytest.raises(NotFound):                        # not a member: no card, and no hint it exists
        shares.card_for(b, rid)


def test_card_photo_is_the_stored_cover_and_private_hosts_are_never_fetched(sign_in):
    a = sign_in("Alex")
    rid = add(a)
    m = db.data().get(f"RECIPE#{rid}", "META")
    db.data().put({**m, "image": "http://127.0.0.1/secret.jpg"})
    assert shares.card_for(a, rid)["photo"] is None
    blobs.put(f"media/{rid}/cover.jpg", _jpeg(), "image/jpeg")
    db.data().put({**m, "image_key": f"media/{rid}/cover.jpg"})
    assert shares.card_for(a, rid)["photo"] == _jpeg()


def test_card_routes_members_viewers_public_links(sign_in):
    a, b, c = sign_in("Alex"), sign_in("Bo"), sign_in("Cy")
    cb = cookbooks.create(a, "Family")["cbid"]
    cookbooks.share(a, cb, "bo@example.test", "viewer")
    rid = add(a, cb)
    r = web_api.handler(_ev(a, "GET", f"/api/recipes/{rid}/card", q={"format": "pdf", "scale": "2", "units": "us"}), None)
    assert r["statusCode"] == 200 and r["isBase64Encoded"] and r["headers"]["content-type"] == "application/pdf"
    assert 'filename="espresso-brownies.pdf"' in r["headers"]["content-disposition"]
    assert base64.b64decode(r["body"])[:5] == b"%PDF-"
    r = web_api.handler(_ev(b, "GET", f"/api/recipes/{rid}/card", q={"layout": "list"}), None)     # viewers too
    assert r["statusCode"] == 200 and r["headers"]["content-type"] == "image/png"
    assert web_api.handler(_ev(c, "GET", f"/api/recipes/{rid}/card"), None)["statusCode"] == 404
    assert web_api.handler(_ev(a, "GET", f"/api/recipes/{rid}/card", q={"format": "gif"}), None)["statusCode"] == 400
    assert web_api.handler(_ev(a, "GET", f"/api/recipes/{rid}/card", q={"v": "x"}), None)["statusCode"] == 400

    token = shares.create(a, rid)["token"]
    r = web_api.handler(_ev(None, "GET", f"/api/public/shares/{token}/card", q={"format": "png"}), None)
    assert r["statusCode"] == 200 and r["headers"]["x-robots-tag"] == "noindex, nofollow"
    shares.revoke(a, rid, token)
    assert web_api.handler(_ev(None, "GET", f"/api/public/shares/{token}/card"), None)["statusCode"] == 404
