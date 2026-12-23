"""App Hub Activity: web actions and Slack messages send names only."""
from recipeagent import apphub_signin, apphub_usage
from recipeagent.handlers import web_api


def test_web_actions_send_name_and_email(monkeypatch):
    sent = []
    monkeypatch.setattr(apphub_usage, "event", lambda **kw: sent.append(kw))
    ev = {"requestContext": {"authorizer": {"jwt": {"claims": {"email": "a@example.test"}}}}}
    web_api._activity("import_start", ev)
    web_api._activity("recipes_list", ev)
    assert sent == [{"app": "recipeagent", "action": "recipe_import", "email": "a@example.test"}]
    assert all(callable(getattr(web_api, name)) for name in web_api.WEB_ACTIONS)


def test_signin_trigger_returns_event_even_when_sending_fails(monkeypatch):
    monkeypatch.setenv("APPHUB_APP", "recipeagent")
    monkeypatch.delenv("APPHUB_USAGE", raising=False)

    def boom(*a):
        raise RuntimeError("down")
    monkeypatch.setattr(apphub_signin, "_send", boom)
    e = {"triggerSource": "TokenGeneration_HostedAuth", "request": {"userAttributes": {"email": "a@example.test"}}, "response": {}}
    assert apphub_signin.handler(e, None) is e
