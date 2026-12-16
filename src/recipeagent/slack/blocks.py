"""Block Kit for recipe cards and lists. Text from recipes is user/web content: escaped for mrkdwn."""

from __future__ import annotations

from recipeagent.settings import get_settings

SOURCE_LABEL = {"text": "Pasted text", "photo": "From photos", "pdf": "From a PDF", "video": "From a video"}


def esc(s: str | None) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def recipe_url(rid: str) -> str:
    return f"{get_settings().site_url}/recipes/{rid}"


def _source_line(meta: dict, view: dict) -> str:
    src = meta.get("source") or {}
    creator = (src.get("creator") or {}).get("name") or (src.get("creator") or {}).get("handle")
    parts = []
    if creator:
        parts.append(f"By {esc(creator)}")
    if src.get("url"):
        parts.append(f"<{src['url']}|{esc(src.get('site') or 'Source')}>")
    else:
        parts.append(SOURCE_LABEL.get(src.get("kind"), "Imported"))
    t = view["times"]["total"]["text"]
    if t:
        parts.append(f"Total {t}")
    if view["servings"]["value"]:
        parts.append(f"Serves {view['servings']['value']:g}")
    return " · ".join(parts)


def card(rid: str, meta: dict, view: dict, table_file_id: str | None) -> list[dict]:
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": view["title"][:150], "emoji": True}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": _source_line(meta, view)}]},
    ]
    if table_file_id:
        blocks.append({"type": "image", "slack_file": {"id": table_file_id}, "alt_text": f"{view['title']} as a table"})
    else:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": ingredients_text(view)[:2900]}})
    notes = []
    if view.get("read_from"):
        notes.append(":mag: Read from an image or video — double-check amounts against the original.")
    if n := len(view["review"]):
        notes.append(f":warning: {n} thing{'s' if n > 1 else ''} to review — fix {'them' if n > 1 else 'it'} on the web.")
    if notes:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "\n".join(notes)}]})
    blocks.append({"type": "actions", "elements": [
        {"type": "button", "text": {"type": "plain_text", "text": "Open recipe"}, "url": recipe_url(rid),
         "action_id": "open_recipe", "style": "primary"},
        {"type": "button", "text": {"type": "plain_text", "text": "Ingredients & steps"}, "action_id": "show_list",
         "value": rid},
    ]})
    return blocks


def ingredients_text(view: dict) -> str:
    lines = ["*Ingredients*"]
    group = None
    for i in view["ingredients"]:
        if i.get("group") and i["group"] != group:
            group = i["group"]
            lines.append(f"_{esc(group)}_")
        amount = f"*{esc(i['amount'])}* " if i["amount"] else ""
        note = f", {esc(i['note'])}" if i.get("note") else ""
        lines.append(f"• {amount}{esc(i['item'])}{note}")
    return "\n".join(lines)


def method_text(view: dict) -> str:
    steps = view["instructions"] or [s["detail"] for s in view["steps"]]
    return "*Method*\n" + "\n".join(f"{n}. {esc(s)}" for n, s in enumerate(steps, 1))


def chunks(text: str, size: int = 2900) -> list[str]:
    """Split long mrkdwn on line boundaries (Slack section text limit is 3000)."""
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > size and cur:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line[:size]
    if cur:
        out.append(cur)
    return out


def duplicate(existing: list[dict], payload: str) -> list[dict]:
    links = ", ".join(f"<{recipe_url(r['rid'])}|{esc(r['title'])}>" for r in existing)
    return [{"type": "section", "text": {"type": "mrkdwn", "text": f"You already have this recipe: {links}."}},
            {"type": "actions", "elements": [{"type": "button", "text": {"type": "plain_text", "text": "Import again anyway"},
                                              "action_id": "import_anyway", "value": payload}]}]
