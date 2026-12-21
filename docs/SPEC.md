# Recipe Agent
## Product and technical specification — v0.1 draft (2026-12-15)

Owner decisions and the reasoning behind them: [`DECISIONS.md`](DECISIONS.md). Reference implementation for
stack, deploy, and evals: `/Users/clayton/Personal/cholesterol-app` (healthagent).

---

## 1. Product intent

Send in a recipe from anywhere (an Instagram/TikTok/YouTube video, a recipe website, a photo of a cookbook page or
a handwritten card, pasted text) and get back one **consistent, structured recipe** with:
- ingredients
- steps, shown as a **tabular recipe** (§4) and as a classic list
- tags
- ratings for each person
- feedback-driven variations
- a grocery list
- nutrition from healthagent

The interfaces are a Slack bot and a website at `recipes.claytondavis.dev` with Google sign-in.

### Confirmed requirements
1. **Ingest** from social video links, recipe-site links, one or more photos, and text. A Slack message with
   several photos is *one* recipe by default. The agent may split it when the photos are clearly separate recipes
   (§3.1).
2. **Normalize** to one schema (§5). Keep the original source, the creator, and metadata, all searchable.
3. **No invented content.** Every field is *stated*, *derived* (computed by code), *inferred with cited
   evidence*, or *missing*. A missing field is flagged back to the person, never filled with a guess (§5.2).
4. **Tabular recipe format** like the reference image, plus a numbered list view.
5. **Cookbooks** (shared lists) owned by a person and shared with others as editor or viewer. **One recipe can
   be in several cookbooks.**
6. **Tags.** One unified concept for categories and tags, **scoped to a cookbook**:
   - AI-selected at import, reusing that cookbook's tags first and creating a new one only when nothing fits.
   - Adding a recipe to another cookbook retags it against *that* cookbook's tags.
   - Editable and creatable by people.
7. **Ratings** on a four-point scale: Awesome / Good / Meh / Bad.
   - Each person with access can rate.
   - Members can also rate *for* their family members.
   - Family members may also have their own login and be linked to their profile.
   - Ratings belong to the recipe version, not the cookbook, so they stay with the recipe in every cookbook.
   - Whether family ratings are visible is a **sharing option** on each membership.
8. **Feedback → variation.** "Too cinnamon forward" produces a proposed new version with a diff and reasons.
   Accepting it makes it the **main** version. Older versions stay available but aren't front and center. Each
   version has its own ratings.
9. **House preferences.** After feedback, the agent *asks* whether it's a house preference ("we don't like
   broccoli"). Confirmed preferences make the agent *suggest* changes on other recipes. It never applies them
   automatically.
10. **Grocery list on the recipe**, scaled to servings, with items you can check off. There is no separate
    grocery feature.
11. **Search** in plain language and with filters, in Slack and on the website.
12. **Scaling** (½×, 2×, custom servings) and **US + metric** units. All conversions are done by code.
13. **Public share links** per recipe: unlisted, noindex, revocable. Nothing is public by default.
14. **healthagent integration in v1:** nutrition per serving and "log this as a meal" (§9).
15. **Cook mode** (big text, screen stays on, check off steps) and **duplicate detection**.

### Non-goals (v1)
Meal planning, a combined shopping list across recipes, a public recipe directory or SEO, a native mobile app (the
PWA covers it), and posting to social networks.

### Success measures (proposed)
- ≥ 95% of ingredients extracted correctly (name + quantity + unit) on the eval set.
- 0 invented quantities or steps on the eval set (critical gate).
- ≥ 85% of recipes render as a valid table without manual edits.
- Median Slack link → recipe card: under 60 s for websites and under 3 min for video.
- Idle cost near $0; whole system under $25/month at personal volume.

---

## 2. Concepts

| Concept | Meaning |
|---|---|
| **Person** | Anyone who can be a rater or have preferences. A person has an optional **login** (Google via Cognito, linked to a Slack user by verified email). |
| **User** | A person with a login. Anyone with a Google account can sign up (§10). |
| **Family member** | A person in someone's household. They may have no login (a kid), or the household can **attach** a login by inviting an email. When that email signs in, it is linked to the existing person, and earlier ratings made on their behalf become theirs. A linked family member rates as themselves, and household members can still rate for them (`rated_by` is recorded). |
| **Household** | A group of people: the creator, their family members, and any linked logins. House preferences belong to the household. In v1 a person belongs to one household. |
| **Cookbook** | A shared list of recipes with members (owner / editor / viewer). Every user has a private default cookbook ("My recipes"). |
| **Recipe** | A single entity that can be **in several cookbooks** (a link, not a copy). Versions, ratings, feedback, and source are shared across all of them. Tags and cook-next position are per cookbook. Removing it from a cookbook only removes the link; it is deleted when no cookbook holds it. The recipe has one **owner**, the person who imported it. Only the owner can create or accept variations and choose the main version. Anyone who can see the recipe can leave feedback, and the owner is notified. Editors of a cookbook holding the recipe can make *corrections* (fixing extraction mistakes, recorded in revision history) and manage that cookbook's tags. |
| **Version** | v1 is the faithful import. Later versions are variations, from feedback or a house preference. The **main** version is the most recently accepted one, unless someone pins another. A version with lower ratings never takes main back on its own. |
| **Tag** | Covers both category and tag (e.g. `holiday`, `side dish`, `crock pot`, `cook next`). Scoped to a cookbook. Has a source: `ai` or `person`. |
| **Rating** | (version, person) → awesome / good / meh / bad. Each person has one current rating per version, and it can be changed. Records `rated_by`. |
| **Membership options** | Set when sharing, and changeable later: role, plus **`show_family_ratings`** (default off). It controls whether the member's family members' ratings are visible to other members of that cookbook. A user's own ratings are always visible to the cookbook's members. |
| **House preference** | A confirmed statement such as "dislikes broccoli" or "finds cinnamon strong", scoped to the household or to one person in it. |
| **Source** | Where the recipe came from: URL, platform, creator handle and name, post date, caption, media, and the import time. |

---

## 3. Experience

### 3.1 Slack (new app `recipe-agent`, same workspace as healthagent)
- **Where it works:** DMs with the bot, plus private channels linked to a cookbook (`/recipe link <cookbook>`).
  DMs go to the user's default cookbook.
- **Import:** post a link, photos, a video file, or text. The bot replies in a thread:
  1. It acknowledges right away (⏳ reaction plus "Reading…").
  2. It posts a **recipe card**: title, creator and source link, times, servings, and tags. It also shows the
     **tabular recipe as a PNG** and a "Needs review" list for any missing fields.
  3. Buttons: *Open* · *Edit tags* · *Rate* (picks a person, then a rating) · *Cook next* · *Give feedback* ·
     *Grocery list* · *Log as meal* · *Share link*.
- **Several photos in one message:** they're treated as one recipe (pages in order). The agent may propose a
  split when it sees separate titles or unrelated dishes. If it isn't sure, it asks with buttons: *One recipe* /
  *N recipes*. A message that holds several recipes is imported as several recipes.
- **Feedback in the thread** ("too cinnamon forward"):
  1. The agent proposes vN+1 as a diff with its reasoning, with *Accept* / *Edit* / *Discard* buttons.
  2. It asks "Save 'finds cinnamon strong' as a house preference?" with *Household* / *Just me* / *No*.
- **Questions:** "what crock pot recipes do we have that the kids rated awesome?" or "something quick with
  chicken thighs". The bot replies with a short ranked list and links.
- **Commands:** `/recipe search <q>` · `/recipe cooknext` · `/recipe link <cookbook>` · `/recipe status` · `/recipe help`.

### 3.2 Website (`recipes.claytondavis.dev`, React + Vite PWA)
- **Library:** search box with filters for tag, cookbook, creator, platform, rating per person, total time,
  and "cook next". Shown as a grid or a list.
- **Recipe page:**
  - header: title, photo, source and creator, servings scaler, units toggle
  - **Table** and **List** tabs
  - grocery list panel
  - ratings strip (one chip per person)
  - tags
  - "Needs review" banner
  - "Suggested for your house" panel (from preferences)
  - version switcher (main shown; "Other versions (2)" collapsed)
- **Import:** paste a link, upload photos or video, or paste text. The PWA **share target** lets you share
  straight from the Instagram or TikTok app.
- **Cook mode:** full-screen steps, the screen stays awake, and ingredients for each step are highlighted.
- **Edit:** fix fields in place. These are *corrections*: they're recorded in revision history and don't create
  a new version.
- **Cookbooks & sharing:** invite by email with a role and a "Show my family's ratings" checkbox. You can also
  add a recipe to more cookbooks (it's retagged for each one), manage family members (add a person, or attach a
  login by email), and manage house preferences.
- **Assistant panel:** the same agent as Slack, scoped to the cookbooks you can see.

### 3.3 Public share link
`/s/<random token>`: read-only, a chosen version (main by default), `noindex`, and revocable. It shows the
recipe, the table, and the creator credit. It never shows ratings, family names, or preferences.

### 3.4 Recipe card file
For people who won't open the site: the recipe page and a public share link both offer the **recipe card** as a
PNG or a PDF (Letter pages), with a *Share…* button for the phone's share sheet. It holds what a public link shows,
at the version, scale, units and view (table or list) on screen.

---

## 4. Tabular recipe format

The reference layout: ingredients down the left. Each step is a cell to the right that spans the rows of
everything it combines. Prep steps with no ingredients ("Preheat oven", "Butter and flour pan") are full-width
rows at the top. The final step spans every row.

### 4.1 Model
The steps form a **forest of operations**:
- Each step has `inputs`: ingredient ids and/or earlier step ids.
- Each step has an `action` (short, e.g. "melt", "mix", "fold in") and optional `detail`, `temp`, and `time`.
- Prep steps have no inputs and `kind: "prep"`.
- A recipe with parts (cake + frosting) is two subtrees, joined by a final "assemble" step.

The AI produces the step graph. **Code** validates it, sets ingredient order, and lays out the table.

### 4.2 Layout algorithm (deterministic, `domain/table.py`)
1. **Validate:**
   - every ingredient is used exactly once
   - every step is used once (except the root)
   - no cycles
   - one root per component
   - "divided" ingredients ("½ cup sugar, divided") are split into one row per use
2. **Order ingredient rows** by walking the tree depth-first, left to right, so each step's inputs end up in
   consecutive rows.
3. **Column** of a step = 1 + the max column of its step inputs (ingredients are column 0). A row that skips a
   column gets an empty filler cell, as in the image where eggs skip "melt" and the first "mix".
4. Each cell spans from the top row to the bottom row of its subtree.
5. **Fallback:** a graph with more than ~8 columns, or a mostly linear sequence (stir-fries, sauces built up
   step by step), shows **List** as the default tab. The table stays available.

Rendering: a React grid component on the website, and a Pillow-drawn PNG for Slack (no headless browser).
Quantities show "US (metric)" as in the image. Metric values are converted by code (§5.3).

---

## 5. Recipe schema

### 5.1 Shape (stored JSON for each version)
```jsonc
{
  "title": "Espresso Brownies",
  "summary": "Fudgy cocoa brownies with espresso.",
  "yield": {"servings": 9, "text": "one 8×8 pan", "prov": "stated"},
  "times": {"prep_min": {"v": 15, "prov": "inferred", "evidence": "video 0:00–0:58"},
            "cook_min": {"v": [30, 40], "prov": "stated"}, "total_min": {"prov": "missing"}},
  "equipment": [{"name": "8×8-in pan", "prov": "stated"}],
  "ingredients": [
    {"id": "i1", "qty": 4, "unit": "oz", "item": "unsalted butter", "note": null,
     "metric": {"qty": 115, "unit": "g", "prov": "stated"}, "aisle": "dairy", "prov": "stated"},
    {"id": "i2", "qty": 1, "unit": "cup", "item": "sugar", "metric": {"qty": 200, "unit": "g", "prov": "derived"}}
    // …
  ],
  "steps": [
    {"id": "p1", "kind": "prep", "action": "Butter and flour an 8×8-in pan"},
    {"id": "p2", "kind": "prep", "action": "Preheat oven", "temp": {"f": 350, "c": 175}},
    {"id": "s1", "action": "melt", "inputs": ["i1"]},
    {"id": "s2", "action": "mix", "inputs": ["s1", "i2", "i3", "i4"]},
    {"id": "s3", "action": "mix", "inputs": ["s2", "i5"]},
    {"id": "s4", "action": "fold in", "inputs": ["s3", "i6", "i7", "i8", "i9"]},
    {"id": "s5", "action": "bake", "inputs": ["s4"], "temp": {"f": 350, "c": 175}, "time_min": [30, 40]}
  ],
  "step_text": ["Melt the butter…"],          // the source's own wording, kept for the List view
  "notes": ["Recipe says 170°C; 350°F is 175°C."],
  "review": [{"field": "times.total_min", "reason": "not stated in source"}],
  "source": {"url": "…", "platform": "instagram", "creator": {"handle": "@…", "name": "…"},
             "posted_at": "…", "caption": "…", "media": ["s3://…"], "imported_at": "…"}
}
```

### 5.2 Provenance (no hallucination)
| `prov` | Meaning | Who sets it |
|---|---|---|
| `stated` | In the source (text, speech, on-screen text, label) | Model, with a pointer to the evidence |
| `derived` | Computed from stated values (unit conversion, scaling, totals) | **Code only** |
| `inferred` | Not stated, but directly visible or implied. Needs an `evidence` reference (e.g. "video 0:42 shows slow cooker") | Model; shown with a dotted underline and an "estimated" tooltip |
| `missing` | Can't be determined | Model or code; added to `review` and shown as "Needs review" |

Rules:
- Quantities and steps are never `inferred` without evidence.
- A quantity the source doesn't give stays `missing` ("salt — amount not given"). It is not set to "1 tsp".
- A validator checks that every `stated` value appears in the extracted source text. The eval gate requires 0
  unsupported values.

### 5.3 Units
- `domain/units.py` converts volume ↔ volume and mass ↔ mass.
- Volume → mass uses an ingredient density table. If the density is unknown, only the original unit is shown.
  Code never guesses.
- Stated metric values (like the image's 115 g) beat converted ones.
- If a source's stated values conflict (350°F written as 170°C), keep both and add a note.

---

## 6. Ingestion pipeline

```
Slack / Web ──► ingress Lambda ──► SQS FIFO (per thread) ──► Step Functions "import" workflow
                                                              ├─ resolve source
                                                              ├─ fetch / download media → S3
                                                              ├─ transcribe (async) + sample keyframes
                                                              ├─ extract (agent, vision) → draft JSON
                                                              ├─ validate + layout table (code)
                                                              ├─ tag (agent, picks from existing tags)
                                                              ├─ dedupe check
                                                              └─ save version 1 → post card / notify web
```

| Source | Approach |
|---|---|
| Recipe website | Fetch through a safe fetcher (healthagent's `sources/` pattern). Use schema.org `Recipe` JSON-LD if present; otherwise readable text plus images. JSON-LD values count as `stated`. |
| Instagram / TikTok / YouTube / Facebook / Pinterest link | `yt-dlp` (container Lambda with ffmpeg) for metadata, caption, creator, and video. Captions often hold the recipe. If the caption says "recipe in bio" or links out, follow the link. Video → Amazon Transcribe plus keyframes about 1/s at scene changes for on-screen text. **If the download fails** (blocked IP, login wall), reply "I couldn't open that — upload the video or a screen recording", with an upload button on the website. |
| Video file / screen recording | Same as above, minus the download step. |
| Photos | Vision extraction, with pages ordered by message order. Handwriting is supported. Unclear handwriting → `missing`, plus a crop of the region in "Needs review". |
| Text | Direct extraction. |

**Dedupe:** match on normalized source URL, or on a similar title plus an ingredient set with Jaccard ≥ 0.8.
The bot asks *Save anyway* / *Open existing* / *Save as a version of existing*.

**Media retention:** originals are kept in S3 (encrypted at rest) for as long as the recipe exists, because they're shown as
the source. Transcripts are stored with the version.

---

## 7. Tags, ratings, variations, preferences

### Tags
- At import, the tagger gets the cookbook's existing tags and picks 2–6. It may create a new tag only when no
  existing tag fits, and it gives a reason. New tags are marked `ai`.
- People can add, remove, rename, and merge tags.
- Tags are **per cookbook**. Adding a recipe to another cookbook runs the tagger against that cookbook's tags.
  Its tags in the first cookbook are not carried over.
- `cook next` is a built-in tag, **shared per cookbook**, with a manual order (drag to reorder on the website;
  `/recipe cooknext` lists it).

### Ratings
- Awesome / Good / Meh / Bad, per (version, person). Ratings belong to the recipe, so they're the same in
  every cookbook that holds it.
- Who can rate: anyone who can see the recipe, for themselves and for people in their household.
- Who sees what (`domain/access.py`). A viewer sees a rating when any of these is true:
  - the rater is in the viewer's household; or
  - the rater is a user who shares a cookbook holding this recipe with the viewer; or
  - the rater is a family member of a user whose membership in such a cookbook has `show_family_ratings` on.

  Hidden ratings are left out of the response, not just greyed out.
- Recipe summary: chips for the main version ("You · Awesome", "Sarah · Good", "Mia · Meh"). Older versions
  show their own ratings in the version switcher.

### Variations (feedback → new version)
1. Feedback is free text, tied to a version. Anyone who can see the recipe can leave it, and it's stored even
   if no variation is accepted. Feedback from anyone other than the owner notifies the owner (Slack DM + web
   badge) with a *Draft variation* button.
2. **Only the recipe owner** can create, accept, or pin variations (`domain/access.py`). The agent proposes a
   variation: a structured diff over ingredients and steps, plus a short reason for each
   change ("Cut cinnamon 1 tsp → ½ tsp; add ¼ tsp nutmeg for warmth without dominance").
3. Accept → it becomes vN+1 and the **main** version. *Edit* opens it in the editor first. *Discard* keeps the
   feedback only.
4. The table layout is re-checked by code after every variation.

### House preferences
- After feedback, the agent asks whether it's a preference (household, just me, or one family member).
  Nothing is saved without a *Yes*.
- When a recipe is viewed or imported, code finds conflicts (an ingredient matches a disliked item; the
  ingredient map is built at extraction). The agent proposes swaps in the "Suggested for your house" panel
  ("Broccoli → snap peas or bok choy"). One click makes it a variation. It is never applied automatically.
- Preferences belong to the viewer's household. Sharing a cookbook doesn't share preferences.

---

## 8. Grocery list (on the recipe)
- Built from the main version's ingredients at the chosen servings. Quantities are scaled by code. Items are
  grouped by `aisle`, which the model assigns at extraction and people can edit.
- Checkbox state is saved per user and per recipe, and resets with a "New trip" button.
- *Copy* / *Share* (share sheet text for Reminders or Notes). In Slack, the *Grocery list* button posts a
  checklist in the thread.

---

## 9. healthagent integration (v1)

**Cross-account Lambda invoke, IAM only, with no public endpoint.** Each app deploys an `integrations` Lambda
with a **resource-based policy** that allows `lambda:InvokeFunction` for exactly one role ARN in the other
account. The caller uses plain `boto3` `lambda.invoke`, so there's no SigV4 HTTP signing, no API keys, and no
shared secrets.

```
recipe account                                      health account
  role recipeagent-healthcaller ──invoke──► healthagent-integrations (resource policy: that role only)
  recipeagent-integrations ◄──invoke── role healthagent-recipecaller
          (resource policy: that role only)
```

- **Why not API Gateway + IAM auth:** healthagent's API is an HTTP API, and HTTP APIs have no resource
  policies. Calling one from another account would need an STS AssumeRole into a role in the target account,
  plus SigV4 signing. That's more moving parts for the same guarantee.
- **Payload:** `{"op": "...", "email": "...", "request_id": "...", ...}`. The callee checks `op` against an
  allow-list and treats `request_id` as an idempotency key.
- **Trust model:** the calling *service* is authenticated by IAM, and it *asserts* which person the call is
  for (by verified email). What limits the damage:
  - healthagent only acts on people who opted in (`integrations.recipeagent: true` in its registry,
    set with `/health integrations enable recipes`).
  - Every write is a *pending proposal* the person must confirm inside healthagent.
  - Nutrition estimates contain no personal data.
- **Contract tests:** a shared JSON Schema for each op lives in both repos, and both in-memory twins are tested
  against it.
- **Config:** the other account's function ARN and role ARN are stored as SSM parameters
  (`/recipeagent/health/function_arn`, `/healthagent/recipes/caller_role_arn`) and passed to the SAM templates.
  They are never hard-coded.

| Op | Direction | Purpose |
|---|---|---|
| `nutrition.estimate` | recipe → health | Send structured ingredients (qty, unit, item, metric) and servings. healthagent does the USDA sourcing and math and returns nutrition per serving with its estimate and coverage fields. Cached for each recipe version. Missing nutrients stay unknown. |
| `meal.propose` | recipe → health | "Log as meal" with servings eaten. healthagent creates a **pending** proposal in that person's `#food-log` thread or on the Today page, with Confirm/Discard. It is never logged without the person confirming in healthagent. |
| `saved_meal.propose` | recipe → health | Optional "Save as usual meal" in healthagent's library (also pending). |
| `recipes.search` | health → recipe | Lets healthagent's `#meal-planning` find recipes the person can see. Returns ids, titles, links, and nutrition if cached. No ratings or preferences. |

Rules:
- The recipe app stores nutrition only as the numbers healthagent returns. It never stores health profile data.
- Only users registered in both apps see nutrition or *Log as meal*.
- healthagent changes (new routes plus a proposal source of `recipe-agent`) are tracked in that repo.

Why not a bot-to-bot Slack conversation: see `DECISIONS.md` §Integration.

---

## 10. Architecture (mirrors healthagent)

| Concern | Choice |
|---|---|
| Account / region | Dedicated recipe account, us-east-1. **No account ids in git** (the repo is public): CLI profile comes from `AWS_PROFILE` in the gitignored `.env.local`; templates use `${AWS::AccountId}`; the health account id and cross-account ARNs are pipeline parameters / SSM values set at bootstrap. |
| Repo | `github.com/davis190/recipe-app` (SSH alias `github.com-davis190`) |
| IaC / deploy | One SAM template + pipeline stack; push to `main` → CodePipeline `recipeagent` → stack `recipeagent-prod` |
| Domains | **`recipes.claytondavis.dev`** is the main domain. `recipe.claytondavis.dev` and `cookbook.claytondavis.dev` send a 301 to it, with path and query kept, via a CloudFront Function on the same distribution. The API is served on the same origin at `/api/*` (CloudFront → HTTP API, so no CORS and no extra DNS record). Cognito hosted UI at `recipes-claytondavis.auth.us-east-1.amazoncognito.com` (no custom auth domain needed). The CloudFront distribution uses the existing ACM cert; its ARN is read from SSM `/recipeagent/site/cert_arn`. DNS is **external**: the stack outputs the CNAME targets, and the owner adds them at the DNS provider. |
| Compute | API Gateway (HTTP API) → Lambda (Python 3.13). Agent on **Bedrock AgentCore Runtime** (Strands, direct code zip, arm64). Media Lambda as a container image (yt-dlp + ffmpeg). |
| Orchestration | SQS FIFO per thread for Slack turns; **Step Functions Standard** for imports (async Transcribe callback, retries, idle cost $0) |
| Data | DynamoDB data table (canonical) + events table (TTL: idempotency, rate limits, usage). S3 for media, PNG renders, and the SPA. AWS-managed encryption at rest — recipe data isn't health data, so no customer-managed KMS key. |
| Search | **S3 Vectors** (Titan Text Embeddings v2) for semantic search, plus structured filters from DynamoDB. Results always limited to cookbooks the caller can see. |
| Speech | Amazon Transcribe |
| Models | Bedrock; ids only in `config/models.yaml`, chosen by evals. Roles: `extractor` (vision), `tagger`, `variation`, `chat`. |
| Auth | Cognito hosted UI with Google, PKCE SPA, HTTP API JWT authorizer. **Open sign-up for any Google account.** A post-confirmation trigger creates the person and their "My recipes" cookbook, and links any pending family-login or cookbook invites for that email. |
| Abuse / cost controls (open sign-up) | Imports and agent turns limited per user (e.g. 30 imports/day, 200 turns/day); per-user daily model spend stop ($1) plus a global stop ($5); video length cap (10 min); upload size caps. Admin `/recipe users` shows usage, and an admin can disable a user. |
| Web | S3 + CloudFront (OAC) at `recipes.claytondavis.dev` (+ redirect aliases). Existing ACM cert. |
| Secrets | SSM `/recipeagent/…` (Slack signing secret, bot token, team id) |
| Cost | No VPC/NAT and no always-on compute. AWS Budget $25/month (alerts at 50/80/100% actual, 100% forecast). Daily spend stop in code, like healthagent. |
| Observability | Redacted log lines (ids, intent, model, tokens, durations). `#recipes-ops` gets alarms, budget notices, and eval results. |

### Code layout (proposed, same shape as healthagent)
```
src/recipeagent/
  domain/      table.py, units.py, scaling.py, schema.py (validation + provenance), versions.py,
               tags.py, ratings.py, preferences.py, grocery.py, dedupe.py, access.py (cookbook roles)
  agent/       app.py, tools.py, context.py, prompts/
  ingest/      resolve.py, web.py (JSON-LD), social.py (yt-dlp), media.py (keyframes), transcribe.py
  handlers/    slack_ingress, agent_worker, import_steps, web_api, integrations_api, ops_notifier
  slack/       verify, api, blocks, render_png.py
  integrations/healthagent.py
  db.py        (DynamoDB + in-memory twin)
web/           React + Vite + TS PWA
infra/         template.yaml, pipeline.yaml, buildspec*.yml
evals/         harness, cases, fixtures
```

### Agent tools (Strands)
`search_recipes`, `get_recipe`, `propose_variation`, `accept_variation`, `set_tags`, `rate`, `set_cook_next`,
`propose_preference`, `confirm_preference`, `grocery_list`, `nutrition`, `propose_meal_log`, `share_link`,
`import_recipe`. Every write tool goes through `domain/access.py` (role check). Every write has an idempotency
key from the turn, a revision check, and a receipt. Confirmations (variation accept, preference save, meal log)
come only from a **button or a later turn**.

### DynamoDB keys (sketch)
| Item | PK | SK |
|---|---|---|
| Person | `PERSON#<pid>` | `PROFILE` (household id, optional login sub/email) |
| Login → person | `LOGIN#<cognito sub>` | `PERSON` (GSI on email for invites and Slack mapping) |
| Household | `HH#<hid>` | `META`, `MEMBER#<pid>` |
| House preference | `HH#<hid>` | `PREF#<prefid>` (optional `person` scope) |
| Pending invite | `INVITE#<email>` | `CB#<cbid>` or `FAMILY#<pid>` |
| Cookbook | `CB#<cbid>` | `META` |
| Membership | `CB#<cbid>` | `MEMBER#<pid>` (role, show_family_ratings; GSI: person → cookbooks) |
| Tag | `CB#<cbid>` | `TAG#<slug>` |
| Cookbook entry | `CB#<cbid>` | `ENTRY#<rid>` (tags for this cookbook, cook-next order, added_by; GSI: recipe → cookbooks) |
| Recipe | `RECIPE#<rid>` | `META` (main version, source summary, created_by) |
| Version | `RECIPE#<rid>` | `V#<n>` |
| Rating | `RECIPE#<rid>` | `RATING#V<n>#<pid>` (rated_by) |
| Feedback | `RECIPE#<rid>` | `FB#<ts>` |
| Grocery checks | `RECIPE#<rid>` | `GROCERY#<uid>` |
| Share link | `SHARE#<token>` | `META` |
| Import job | `JOB#<id>` | `META` |

---

## 11. Privacy & security
- Every read and write is scoped to the caller's cookbook memberships. The person comes from the verified JWT
  email or the Slack user → email mapping, never from a request parameter.
- Public links: 128-bit random tokens, `noindex`, revocable, and they show only recipe content.
- No recipe content or family names in logs.
- Fetching: SSRF-safe fetcher (no private IPs), size and time limits. Downloaded media is treated as untrusted.
- Source credit is always shown. Recipes are for personal use, and public links credit and link back to the
  creator.

---

## 12. Evaluations (required before release)
- **Dataset:** about 60 sources, covering:
  - ~15 recipe sites (JSON-LD and plain)
  - ~15 short-form videos (spoken only, captions only, on-screen text only, mixed)
  - ~10 cookbook photos (one and several pages)
  - ~5 handwritten cards
  - ~10 text pastes
  - ~5 messages with several recipes

  Each has gold JSON. Media is stored privately in S3 `evals/private/`, not git.
- **Code checks (critical):**
  - 0 unsupported `stated` values
  - 0 invented quantities
  - valid step graph
  - every ingredient used
- **Metrics:**
  - ingredient precision and recall
  - exact quantity and unit match
  - step coverage
  - table-valid rate
  - tag precision (judged against the existing tag list)
  - split/merge accuracy for photos
  - preference conflict detection
  - variation quality (pinned judge: addresses the feedback, makes minimal changes, recipe still cookable)
- **Suites:** `smoke` (deploy gate when prompts, tools, models, or policy change), `full`, `matrix` (model
  selection). Same harness as healthagent.

---

## 13. Delivery plan
1. **Foundation:** account bootstrap, pipeline, Cognito + Google, cookbooks / members / family, DynamoDB twin,
   tests.
2. **Core recipe:** schema, provenance validator, units, table layout + web renderer, text and website import,
   recipe page.
3. **Media:** photos (one and several), video files, social links via yt-dlp + Transcribe, upload fallback.
4. **Slack:** app manifest, ingress/worker, recipe card + PNG, buttons, channel ↔ cookbook links.
5. **Organize:** tags (AI + editable), cook next, ratings, search (S3 Vectors), dedupe.
6. **Feedback:** variations, versions UI, house preferences + suggestions.
7. **Extras:** grocery list, cook mode, public share links, PWA share target.
8. **healthagent:** integration APIs on both sides, nutrition panel, *Log as meal*.
9. **Evals + release gate.**

---

## 14. Open questions
None open.

Resolved 2026-12-15: only the recipe owner creates and accepts variations; one household per person in v1;
the repo stays public with no account ids in git; tags and cook next are per cookbook; main never goes back to an older version
automatically; one recipe can be in several cookbooks and keeps its ratings, but is retagged in each;
showing family ratings is a sharing option; open sign-up; account and cert; healthagent changes OK
(cross-account Lambda invoke).
