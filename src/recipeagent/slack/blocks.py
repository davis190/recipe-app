"""Block Kit for recipe cards and lists. Text from recipes is user/web content: escaped for mrkdwn."""

from __future__ import annotations

import json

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


RATING_LABEL = {"awesome": "Awesome", "good": "Good", "meh": "Meh", "bad": "Bad"}
RATING_EMOJI = {"awesome": ":star-struck:", "good": ":slightly_smiling_face:", "meh": ":neutral_face:",
                "bad": ":face_with_diagonal_mouth:"}


def card(rid: str, meta: dict, view: dict, table_file_id: str | None, *, cbid: str | None = None,
         tags: list[dict] | None = None, cook_next: bool = False, similar: list[dict] | None = None,
         house: list[dict] | None = None) -> list[dict]:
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
    if similar:
        links = ", ".join(f"<{recipe_url(x['rid'])}|{esc(x['title'])}>" for x in similar[:3])
        notes.append(f":repeat: Looks like one you already have: {links}")
    for h in (house or [])[:3]:
        who = "Your household" if h["who"] == "Household" else esc(h["who"])
        notes.append(f":house: {who}: {esc(h['statement'])} — this has {esc(', '.join(h['ingredients'][:3]))}.")
    if notes:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "\n".join(notes)}]})
    if tags or cook_next:
        line = " ".join(f"`{esc(t['name'])}`" for t in tags or [])
        if cook_next:
            line = f":pushpin: Cook next  {line}".strip()
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": line}]})
    elements = [
        {"type": "button", "text": {"type": "plain_text", "text": "Open recipe"}, "url": recipe_url(rid),
         "action_id": "open_recipe", "style": "primary"},
        {"type": "button", "text": {"type": "plain_text", "text": "Ingredients & steps"}, "action_id": "show_list",
         "value": rid},
        {"type": "button", "text": {"type": "plain_text", "text": "Rate"}, "action_id": "rate", "value": rid},
        {"type": "button", "text": {"type": "plain_text", "text": "Feedback"}, "action_id": "feedback_hint",
         "value": rid},
        {"type": "button", "text": {"type": "plain_text", "text": "Grocery list"}, "action_id": "grocery", "value": rid},
        {"type": "button", "text": {"type": "plain_text", "text": "Share link"}, "action_id": "share_link",
         "value": rid},
    ]
    if cbid:
        elements.append({"type": "button", "text": {"type": "plain_text", "text": "Cook next"},
                         "action_id": "cook_next", "value": json.dumps({"rid": rid, "cbid": cbid})})
    blocks.append({"type": "actions", "elements": elements})
    return blocks


def rate_picker(rid: str, title: str, raters: list[dict], current: dict[str, str]) -> list[dict]:
    """Ephemeral: one menu per person the clicker can rate for (themselves + household; at most 20)."""
    rows = []
    for p in raters[:20]:
        who = "You" if p["you"] else esc(p["name"])
        sel = {"type": "static_select", "action_id": f"rate_pick:{p['pid']}",
               "placeholder": {"type": "plain_text", "text": "Rate…"},
               "options": [{"text": {"type": "plain_text", "text": RATING_LABEL[v]}, "value": f"{rid}|{p['pid']}|{v}"}
                           for v in RATING_LABEL] + [{"text": {"type": "plain_text", "text": "Clear"},
                                                      "value": f"{rid}|{p['pid']}|"}]}
        if v := current.get(p["pid"]):
            sel["initial_option"] = next(o for o in sel["options"] if o["value"].endswith(f"|{v}"))
        rows.append({"type": "section", "text": {"type": "mrkdwn", "text": f"*{who}*"}, "accessory": sel})
    return [{"type": "section", "text": {"type": "mrkdwn", "text": f"Rate *{esc(title)}*"}}, *rows]


def ratings_line(chips: list[dict]) -> str:
    return " · ".join(f"{'You' if c['you'] else esc(c['name'])} {RATING_EMOJI[c['value']]} "
                      f"{RATING_LABEL[c['value']]}" for c in chips)


def recipe_list(title: str, rows: list[dict], *, numbered: bool = False) -> list[dict]:
    """Search results / cook next: a short list of links."""
    if not rows:
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f"{title}: nothing yet."}}]
    lines = []
    for n, r in enumerate(rows[:15], 1):
        bits = [f"<{recipe_url(r['rid'])}|{esc(r['title'])}>"]
        if r.get("total_min"):
            bits.append(f"{r['total_min']} min")
        if r.get("ratings"):
            bits.append(ratings_line(r["ratings"][:3]))
        lines.append(f"{f'{n}.' if numbered else '•'} " + " · ".join(bits))
    more = f"\n_…and {len(rows) - 15} more on the web._" if len(rows) > 15 else ""
    return [{"type": "section", "text": {"type": "mrkdwn", "text": f"*{esc(title)}*\n" + "\n".join(lines) + more}}]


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


def proposal(rid: str, title: str, p: dict) -> list[dict]:
    """A suggested variation in the thread: the changes with reasons, then Accept / Edit / Discard (owner)."""
    if p["status"] == "failed":
        return [{"type": "section", "text": {"type": "mrkdwn", "text": f":warning: {esc(p.get('error'))}"}}]
    if p["status"] == "nothing":
        return [{"type": "section", "text": {"type": "mrkdwn", "text":
                 "Thanks — I saved that feedback. It doesn't call for changing the recipe."}}]
    lines = [f"*Suggested variation of {esc(title)}*" + (f" — {esc(p['summary'])}" if p.get("summary") else "")]
    for c in p["changes"]:
        lines.append(f"• {esc(c['label'])}" + (f"\n    _{esc(c['reason'])}_" if c.get("reason") else ""))
    value = json.dumps({"rid": rid, "propid": p["propid"]})
    return [{"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}},
            {"type": "actions", "elements": [
                {"type": "button", "text": {"type": "plain_text", "text": "Accept"}, "style": "primary",
                 "action_id": "accept_variation", "value": value},
                {"type": "button", "text": {"type": "plain_text", "text": "Edit on the web"},
                 "action_id": "open_recipe", "url": f"{recipe_url(rid)}?proposal={p['propid']}"},
                {"type": "button", "text": {"type": "plain_text", "text": "Discard"}, "action_id": "discard_variation",
                 "value": value}]}]


def preference_ask(rid: str, fbid: str, statement: str, others: list[dict]) -> list[dict]:
    """Ask the person who gave the feedback whether it's a house preference. Nothing is saved without a yes."""
    def btn(text: str, scope: str, style: str | None = None) -> dict:
        b = {"type": "button", "text": {"type": "plain_text", "text": text[:70]},
             "action_id": f"pref_save:{scope}", "value": json.dumps({"rid": rid, "fbid": fbid, "scope": scope})}
        return b | ({"style": style} if style else {})

    buttons = [btn("Household", "household", "primary"), btn("Just me", "me"),
               *[btn(f"Just {o['name']}", o["pid"]) for o in others[:3]], btn("No", "no")]
    return [{"type": "section", "text": {"type": "mrkdwn", "text":
             f"Save “{esc(statement)}” as a house preference? I'd use it to suggest changes to other recipes — "
             "never to change them on my own."}},
            {"type": "actions", "elements": buttons}]


def feedback_dm(rid: str, title: str, who: str, text: str, fbid: str) -> list[dict]:
    return [{"type": "section", "text": {"type": "mrkdwn", "text":
             f"*{esc(who)}* left feedback on <{recipe_url(rid)}|{esc(title)}>:\n> {esc(text)}"}},
            {"type": "actions", "elements": [
                {"type": "button", "text": {"type": "plain_text", "text": "Draft a variation"}, "style": "primary",
                 "action_id": "draft_variation", "value": json.dumps({"rid": rid, "fbid": fbid})},
                {"type": "button", "text": {"type": "plain_text", "text": "Open recipe"}, "action_id": "open_recipe",
                 "url": recipe_url(rid)}]}]


def grocery_list(rid: str, title: str, groups: list[dict]) -> list[dict]:
    """The grocery list as a checklist in the thread (check-offs live on the web page)."""
    lines = [f"*Grocery list — {esc(title)}*"]
    for g in groups:
        lines.append(f"\n_{esc(g['label'])}_")
        lines += [f"☐ {esc(' '.join(x for x in (i['amount'], i['item']) if x))}" for i in g["items"]]
    out = [{"type": "section", "text": {"type": "mrkdwn", "text": part}} for part in chunks("\n".join(lines))]
    out.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                f"<{recipe_url(rid)}?grocery=1|Check items off on the web>"}]})
    return out
