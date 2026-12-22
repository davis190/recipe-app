"""Web API: identity comes only from verified JWT claims; routing; error mapping; site publisher."""

import io
import json
import zipfile

from recipeagent.handlers import site_deployer, web_api


def ev(path, method="GET", body=None, email="alex@example.test", verified="true", sub=None, name="Alex"):
    claims = {"email": email, "email_verified": verified, "sub": sub or f"sub-{email}", "name": name}
    e = {"rawPath": path, "requestContext": {"http": {"method": method}, "authorizer": {"jwt": {"claims": claims}}}}
    if body is not None:
        e["body"] = json.dumps(body)
    return e


def call(*a, **kw):
    r = web_api.handler(ev(*a, **kw), None)
    return r["statusCode"], json.loads(r["body"])


def test_unverified_email_is_refused_and_unknown_route_404():
    assert call("/api/me", verified="false")[0] == 403
    assert call("/api/nope")[0] == 404


def test_me_creates_account_on_first_call():
    s, b = call("/api/me")
    assert s == 200 and b["person"]["name"] == "Alex" and b["person"]["email"] == "alex@example.test"
    assert len(b["household"]) == 1 and b["household"][0]["you"] is True
    s, b = call("/api/cookbooks")
    assert [c["name"] for c in b["cookbooks"]] == ["My recipes"]


def test_cookbook_sharing_flow_over_http():
    _, b = call("/api/cookbooks", "POST", {"name": "Holidays"})
    cbid = b["cbid"]
    s, b = call(f"/api/cookbooks/{cbid}/members", "POST",
                {"email": "bo@example.test", "role": "editor", "show_family_ratings": True})
    assert s == 200 and b["status"] == "invited"
    # Bo signs in → membership claimed; Bo can't rename (owner only)
    _, b = call("/api/cookbooks", email="bo@example.test", name="Bo")
    assert any(c["cbid"] == cbid and c["role"] == "editor" for c in b["cookbooks"])
    s, b = call(f"/api/cookbooks/{cbid}", "PATCH", {"name": "x"}, email="bo@example.test")
    assert s == 403 and "owner" in b["error"]
    # outsider sees nothing
    assert call(f"/api/cookbooks/{cbid}", email="out@example.test")[0] == 404
    s, b = call(f"/api/cookbooks/{cbid}")
    assert [m["name"] for m in b["members"]] == ["Alex", "Bo"]


def test_household_family_and_attach_login_over_http():
    _, kid = call("/api/household/members", "POST", {"name": "Mia"})
    s, b = call(f"/api/household/members/{kid['pid']}/login", "POST", {"email": "mia@example.test"})
    assert s == 200 and b["pending_email"] == "mia@example.test"
    _, me = call("/api/me", email="mia@example.test", name="Mia R")
    assert me["person"]["pid"] == kid["pid"] and len(me["household"]) == 2


def test_bad_input_is_400_not_500():
    assert call("/api/cookbooks", "POST", {"name": ""})[0] == 400
    r = web_api.handler({**ev("/api/cookbooks", "POST"), "body": "not json"}, None)
    assert r["statusCode"] == 400


def test_site_deployer_publishes_zip_config_and_invalidates():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("index.html", "<html></html>")
        z.writestr("assets/app-123.js", "console.log(1)")
        z.writestr("../evil.txt", "x")
    puts, inval = [], []

    class S3:
        def get_object(self, **kw):
            return {"Body": io.BytesIO(buf.getvalue())}

        def put_object(self, **kw):
            puts.append(kw)

    class CF:
        def create_invalidation(self, **kw):
            inval.append(kw)

    n = site_deployer.publish({"SourceBucket": "a", "SourceKey": "k", "SiteBucket": "s", "DistributionId": "d",
                               "Config": {"clientId": "c"}}, S3(), CF())
    keys = {p["Key"]: p for p in puts}
    assert n == 2 and "../evil.txt" not in keys
    assert keys["index.html"]["CacheControl"] == "no-cache"
    assert "immutable" in keys["assets/app-123.js"]["CacheControl"]
    assert json.loads(keys["config.json"]["Body"]) == {"clientId": "c"} and inval


def test_footer_feedback_goes_to_app_hub_as_the_signed_in_person(monkeypatch):
    from recipeagent import apphub_feedback
    from recipeagent.handlers import web_api

    got = []
    monkeypatch.setattr(apphub_feedback, "web_submit", lambda **kw: got.append(kw) or "FB-WEBWEB")
    ev = {"body": json.dumps({"text": "the timer resets", "page": "/r/1", "screenshot": "data:image/png;base64," + "A" * 100_000})}
    assert web_api.feedback({"pid": "p1", "email": "pat@example.test"}, ev, {}) == {"id": "FB-WEBWEB"}
    assert got[0]["email"] == "pat@example.test" and got[0]["body"]["page"] == "/r/1"
