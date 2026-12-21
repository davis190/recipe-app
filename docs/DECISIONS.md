# Decisions

Owner answers from 2026-12-15 unless noted. "Spec" = `docs/SPEC.md`.

## Owner answers (2026-12-15)
| Topic | Decision |
|---|---|
| Users | Several people. Recipes live in **cookbooks** (shared lists) that can be shared with others. |
| Ratings | Every person with access can rate. Members can also rate for **family members** they add (no login). Scale: Awesome / Good / Meh / Bad. |
| Hosting | New AWS account, new Slack bot in the healthagent workspace, `recipes.claytondavis.dev`. |
| healthagent | Integration is in v1 (see §Integration). |
| Social video | Try the link; if that fails, ask for an upload or screen recording. |
| Discovery | Recipes come from websites (search) and Instagram, shared from the phone. |
| Photos | Several photos in one Slack message = one recipe by default. Several single-photo recipes in one message are also supported. |
| Source metadata | Extract creator, source, and other metadata, all searchable. |
| Missing info | Don't guess. Flag it back for review. |
| Categories + tags | **One concept: "Tags."** AI picks from existing ones and creates new ones only when nothing fits. People can edit and create them. |
| Feedback | Yes: proposed variation with a diff, then accept or reject. |
| Preferences | Ask before saving a **house preference**. Use it to *suggest* edits on other recipes; never force them. |
| Versions | Ratings are per version. The most recent variation is main; older ones are available but not front and center. |
| Grocery list | Lives on the recipe. No separate grocery feature. No meal planning. |
| Public sharing | Per-recipe unlisted links. Nothing is public or searchable by default. |
| Models / budget | Bedrock, chosen by evals. $25/month budget alarm. |

## Owner answers, round 2 (2026-12-15)
| Topic | Decision |
|---|---|
| Family logins | Family members may or may not have a login. Logins are **attached** to an existing person (rating history carries over). Both kinds must work. |
| Tags / cook next | Shared per cookbook. |
| Main version | Never goes back to an older version automatically; "make main" is manual. |
| Multiple cookbooks | One recipe can be in several cookbooks (link, not copy). Ratings stay with the recipe. Tags are dropped and the recipe is **retagged** for each cookbook. |
| Family rating visibility | A sharing option on each membership (`show_family_ratings`, default off). |
| Sign-up | Open to any Google account, with per-user rate and spend limits. |
| Account | Dedicated recipe account (id and admin profile in `.env.local`, gitignored). Repo is public; **account ids stay out of git**, and ARNs come from `${AWS::AccountId}`, SSM, or bootstrap parameters. |
| Domains | Main domain `recipes.claytondavis.dev`. `recipe.` and `cookbook.` redirect (301) to it. Existing ACM cert covers all of them plus wildcards. DNS is external, so the owner adds the CNAMEs. |
| Repo | `github.com/davis190/recipe-app` |
| healthagent changes | Approved. Auth between accounts: see below. |

## Owner answers, round 3 (2026-12-15)
| Topic | Decision |
|---|---|
| Variations | Only the **recipe owner** (whoever imported it) creates, accepts, or pins variations, which changes main in every cookbook. Others leave feedback, which notifies the owner. Cookbook editors can still make corrections and manage that cookbook's tags. |
| Households | One household per person in v1. |
| Repo | Stays public. **No AWS account ids in git**: `.env.local` (gitignored) holds them locally; templates use `${AWS::AccountId}`; the other account's ids and ARNs are bootstrap parameters or SSM values. |

## Integration with healthagent
| Option | Verdict | Why |
|---|---|---|
| Slack bot-to-bot (recipe bot posts, healthagent reads and logs) | Rejected | Bots normally ignore bot messages. A bot post would get around healthagent's rule that only the owner confirms (later turn or button). Structure (grams, servings) is lost in chat text. Health details would leak into recipe channels. |
| Give each app access to the other's data store | Rejected | Couples the schemas, gives too broad access across accounts, and neither app's rules (owner gate, provenance) get enforced. |
| **Small service-to-service contract over IAM across accounts** | **Chosen** | Narrow, typed contract. healthagent keeps owning nutrition math and logging confirmations. People are matched by verified email. Easy to test with the in-memory twins. |

**Transport (2026-12-15):** cross-account `lambda:InvokeFunction`. Each side's `integrations` function has a
resource policy allowing exactly one caller role ARN from the other account. Rejected: API Gateway with IAM auth.
healthagent uses an HTTP API, which has no resource policies, so it would need AssumeRole into the target
account plus SigV4 signing, with no extra benefit. Also rejected: shared API keys (a secret to rotate, weaker
than IAM). Each person has to opt in on the healthagent side, and every write is a pending proposal confirmed
there.

## Aligned with healthagent
SAM + CodePipeline, Python 3.13 + Strands on AgentCore (direct code zip), SSM secrets, DynamoDB + in-memory twin,
SQS FIFO per thread, Cognito + Google with a PKCE SPA on S3/CloudFront, evals harness (`python -m evals.run
--suite …`) as the deploy gate, model ids only in `config/models.yaml`, no VPC/NAT, idle cost near zero.

## New in this app (proposed)
| Choice | Why |
|---|---|
| Step Functions Standard for imports | Multi-step and async (Transcribe callback), retries per step, $0 idle. |
| Container-image Lambda for media (yt-dlp + ffmpeg) | Binaries are too large for a zip layer. |
| S3 Vectors for semantic search | Serverless, pay per use. OpenSearch Serverless has a large monthly minimum. |
| Pillow PNG for the Slack table | Slack can't render the table. A headless browser is heavy. |
| Provenance on every field (`stated` / `derived` / `inferred` + evidence / `missing`) | Makes "don't hallucinate" checkable by code and evals. |
| Corrections edit in place; feedback creates versions | Fixing an extraction typo shouldn't split the ratings. |
| AWS-managed encryption (no customer KMS key) | Recipes aren't health data; saves ~$1/month per key and a key policy to maintain. |
| API on the same origin (`/api/*` via CloudFront); Cognito's own hosted-UI domain | No CORS, no extra DNS records or certificates; matches healthagent. |
| Accounts are created on the first API call (`people.sign_in`), not by a Cognito trigger | One code path for every sign-in; idempotent; works the same in tests. |
| Reverse-index items (`PERSON#<pid>` / `CB#<cbid>`) instead of a GSI | Strongly consistent reads, and the in-memory twin stays a plain key-value store. |
| Google sign-in turns on when `/recipeagent/web/google_client_id` exists in SSM | The first deploy works before the OAuth client exists. |

## Phase 2 (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Models | Extractor = Opus 4.6 (`us.anthropic.claude-opus-4-6-v1`, bedrock-runtime), fallback Sonnet 4.6. Ids only in `src/recipeagent/config/models.json` | Every Anthropic Marketplace agreement was accepted (owner-approved), but the 5.5 / 5 / Opus 4.8 models still return 403 for this account; 4.6 works, structured outputs included. Re-probe before switching; switch only with eval results |
| Structured outputs on Bedrock | No nullable fields in the extraction schema: "absent" is `0` / `""`, converted to null in code before anything reads the draft | Bedrock caps a schema at 16 union-typed fields (ours had 28) |
| Thinking | Off for the extractor | With adaptive thinking on, Bedrock rejects the extraction grammar as too large. Live output without thinking was faithful on three real recipes |
| Import execution | Same Lambda, invoked asynchronously (`InvocationType=Event`) with the job id; the browser polls `/api/imports/{id}` | Text and web imports finish in ~10–30 s; Step Functions arrives with video (phase 3), where Transcribe is asynchronous |
| Fetching pages | Honest User-Agent (`RecipeAgent/0.1`); a site that blocks it gets "paste the recipe text instead" | Not disguising the fetcher as a browser. Some large publishers (e.g. Dotdash Meredith: Allrecipes, Serious Eats, Simply Recipes) block it; King Arthur, Budget Bytes and others work |
| Prep steps | Code removes prep steps from any step's inputs | They're full-width rows above the table; the model sometimes lists them as inputs to "bake" |
| Spend & limits | 30 imports/person/day; $1/person/day and $5/day overall model spend (events table counters) | Open sign-up (SPEC §10) |
| Recipe images | The page's own image URL (https only), loaded with `no-referrer` | Phase 3 stores media in S3 |
| Alerts | Budget/alarm notifications post to Slack once the bot exists (phase 4); until then SNS has no subscriber | Owner, 2026-12-16 |

## Phase 3 (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Upload path | Browser → presigned S3 POST (`uploads/<pid>/…`, exact content type, size-capped) → `POST /imports {uploads}`. The worker re-checks ownership (key prefix) and real type (magic bytes) | Large files never pass through API Gateway; nobody can import someone else's upload |
| Batches | Up to 10 photos (one recipe unless they're clearly separate), or one PDF, or one video | Matches the Slack rule (SPEC §3.1) |
| PDFs | Claude reads the PDF itself; the text layer (pypdf) is only for grounding. Max 30 pages / 15 MB | A website printed to PDF interleaves columns in its text layer; the model handles the layout, code still checks the result against the real text |
| Photos & scans | Grounded against the model's own `transcript` field; the recipe is marked `read_from` and the page says to double-check amounts against the original (kept and shown) | There's no independent text to check against; being honest about it beats pretending |
| Video | ffmpeg stills (≤ 16, evenly spaced) for on-screen text + Amazon Transcribe for speech + the caption; ≤ 10 minutes | Recipe reels put amounts on screen and in captions more often than in speech |
| No Step Functions (spec §6 said Step Functions) | One import-worker Lambda (15 min, 2 GB, ffmpeg layer) polls Transcribe | Transcribe finishes short clips in well under a minute; one function is simpler to run and test. Revisit if videos get long |
| ffmpeg | Static arm64 build 6.0.1 (GPLv3), downloaded at build time and pinned by sha256 | No container image / ECR needed |
| Social links | yt-dlp (pinned; bump when platforms change). Blocked or login-walled → use the caption if it has the recipe, else ask for an upload or screen recording | Platforms often refuse cloud IPs (SPEC §6) |
| Media retention | `media/<rid>/` kept with the recipe and deleted with it; `uploads/` and `transcripts/` expire after 3 days | SPEC §6 |
| Stated metric values | Shown exactly as the source states them ("106 g"); only converted values round to 5 g/ml | A live import showed "106 g" displayed as "105 g" |

## Phase 4 — Slack (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Request URL | `https://recipes.claytondavis.dev/api/slack/events` (CloudFront → HTTP API route with no JWT authorizer; the handler verifies Slack's HMAC) | One stable URL on the real domain; nothing account-specific in the manifest |
| Who can use the bot | Any member of the configured workspace (`slack/team_id`); they're matched to a recipes account by their Slack profile email, and an account is created on first use (same as a first Google sign-in) | Open sign-up; one person whether they come from Slack or the web |
| Where recipes go | DM → the person's "My recipes"; a channel → the cookbook linked with `/recipe link <cookbook>` (editors only); unlinked channels get one hint, then silence | Cookbook roles stay the only permission system |
| What triggers an import | Top-level messages with files, links (≤ 3), or recipe-length text. Short DMs get help; short channel chatter is ignored; thread replies are ignored until feedback (phase 6) | Avoid importing conversation |
| Results | ⏳ on the message, then a card in its thread: title, credit, total time, servings, the table as an image (uploaded privately, shown with `slack_file`), review/"read from an image" notes, *Open recipe* and *Ingredients & steps* | SPEC §3.1; Slack can't draw the table |
| Duplicate links | Card with links to the existing recipe(s) and *Import again anyway* | Same rule as the web |
| Processing | Ingress claims the event in the events table, enqueues to SQS FIFO (group = channel), acks; worker (2 min) handles messages, buttons and `/recipe`; imports still run in the import worker, which posts the card | Slack's 3 s ack; the same import path as the web |
| Alerts | SNS ops topic → ops-notifier Lambda → `slack/ops_channel` (logged only until set) | Owner: alerts post to Slack |
| Not yet | Ratings, tags, cook next, search, feedback/variations, grocery list buttons | Arrive with phases 5–7 |

## Phase 5 — Organize (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Tagger | Sonnet 4.6 (effort low) picks up to 6 tags from the cookbook's tags, reusing them; code accepts at most 2 new per recipe (4 while the cookbook has < 10 tags), needs a reason for each new one, and never makes "cook next". ~1–2 s, ~$0.003 | SPEC §7; reuse is enforced in code, not left to the model |
| When it runs | In the import worker after an import (the job is "done" only after tagging), and when a recipe is added to another cookbook (async invoke of the import worker). Best effort: failures or the spend cap leave it untagged. Once a person sets a recipe's tags in a cookbook, the AI never touches them there | The web API has no Bedrock access and stays fast |
| Tag edits | Editors add/remove per recipe, rename (onto an existing name = merge) and delete per cookbook; viewers see them | SPEC §2 |
| Cook next | A position on the cookbook entry (`next`), editors add/remove/reorder; `/recipe cooknext` lists it | Built-in, not a tag (SPEC §7) |
| Ratings | Stored per (version, person) on the recipe, mirrored as `{pid: value}` on each cookbook entry for listings/search; visibility computed per viewer in `ratings.py` (household; members of a shared cookbook; their families only with `show_family_ratings`) | SPEC §7. Listings use the cookbook being viewed, which can only show fewer ratings than the recipe page, never more |
| Search (spec §10 said S3 Vectors) | Word search (every word must match title, tags, ingredient words, creator or site; plural-insensitive, prefix) + filters (tag, cook next, rating, total time, creator, platform) over the entries of the caller's cookbooks | At family scale this is milliseconds with zero idle cost and nothing to keep in sync. Semantic search ("something quick with chicken thighs") comes with the assistant, where S3 Vectors earns its keep |
| Dedupe | Same URL is asked before importing (phase 2). After an import, ingredient-set + title similarity flags "looks like one you already have" on the recipe and the Slack card; nothing is merged or blocked | People keep variants on purpose |
| Slack | Card shows tags and has *Rate* (an ephemeral picker for you and your household) and *Cook next* (toggle); `/recipe search <words>`, `/recipe cooknext` | SPEC §3.1 |
| Account merges | Ratings and recipe ownership move with a merged solo account (newer rating wins) | Found while adding ratings |

## Phase 6 — Feedback, variations, house preferences (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Variation model | Opus 4.6, effort medium, adaptive thinking (Sonnet 4.6 fallback); live: 1–20 s, $0.01–0.025 per suggestion; 40 suggestions/day per person on top of the spend caps | Quality of a small, sensible change matters more than speed; it runs in the import worker, the UI polls |
| Diff, not a rewrite | The model returns ops (change/add/remove an ingredient or step, each with a reason); **code** applies them: ids, step wiring (each input used by exactly one step; a step left with nothing to combine is removed), derived metric amounts, °C, table layout, and the human-readable labels ("1/4 tsp vanilla → 1/8 tsp") from before/after values. Ops that don't apply are dropped | SPEC §5/§7 rule: the model never decides layout or does arithmetic; labels can't misreport what changed |
| "Edit" | Untick changes before accepting; after accepting, corrections work on the new version as usual. Slack's *Edit* opens the suggestion on the web | Simplest edit that keeps every saved version consistent |
| Versions | Accept → vN+1 becomes main. *Make main* (owner) pins any version; nothing moves main on its own. Each version has its own ratings; listings show main's. Variations drop the source's free-text method (steps carry it) | SPEC §2 |
| Who | Anyone who can see a recipe leaves feedback; only the owner drafts, accepts, discards and pins. Others' feedback → owner's inbox (nav badge) and a Slack DM with *Draft a variation* if the owner uses Slack. The owner sees all feedback; others see their own | SPEC §7 |
| Slack feedback | A reply in a thread holding a recipe card is feedback (ingress checks the thread map in DynamoDB, so other thread chatter never reaches the worker; one-word replies are ignored). Several recipes in one thread → "which recipe?" buttons | SPEC §3.1 |
| House preferences | The model proposes a candidate with the suggestion; only the feedback's author can save it (Household / Just me / a family member / No). Conflicts are found by code (every word of a preference ingredient appears in a recipe ingredient). The panel offers *Suggest a change* (owner) and *Not for this recipe*; a version made for a preference stops flagging it | SPEC §7: suggest, never force |
| Known gap | Feedback from someone other than the owner gets its preference question only once the owner drafts from it (the candidate comes from that model call) | Avoids a model call per comment; revisit with the assistant |

## Phase 7 — Grocery list, cook mode, share links, PWA (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Grocery list | Built by code from the version being viewed at the chosen scale and units, grouped by aisle in store order. The same item in the same unit is summed; anything else stays separate rather than guessing a conversion. Check-offs are per person and recipe, keyed by item words + unit so they survive scaling and variations; *New trip* clears them. *Copy* / *Share* give plain text without checked items. Editors can change an ingredient's aisle (a correction) | SPEC §8 |
| Slack | Card buttons *Grocery list* (checklist posted in the thread; check-offs live on the web) and *Share link* (editors; ephemeral) | SPEC §3.1 |
| Share links | `/s/<token>` (128-bit random). Owner or editors create; the creator or the owner revokes. A link follows main unless made from a specific version. The response carries title, image, source credit and the view — never ratings, names, feedback, preferences or cookbooks. `X-Robots-Tag: noindex` on the API response and on `/s/*` pages (own CloudFront behavior + `no-referrer`), plus a robots meta tag | SPEC §3.3 |
| Unauthenticated route | Only `GET /api/public/*` (its own HTTP API route with no authorizer, same Lambda); the handler serves only the `PUBLIC` table there and never calls `caller()` | Keeps "the caller is the verified JWT" true for everything else |
| Cook mode | Full-screen steps (prep first), big text, each step's own ingredients with amounts, check-off saved in the browser, Screen Wake Lock re-acquired when the tab returns. Also on share links | SPEC §3.2; works without an account |
| PWA | Manifest + a minimal service worker (no fetch handler, no cache) so it installs and registers as a share target: `GET /share?url&text&title` → import box prefilled. Android Chrome supports share targets; iOS Safari doesn't (use the Slack DM or paste there). Sign-in now returns to the page you came from | Caching recipes offline isn't worth stale-data bugs yet |

## Phase 8 — healthagent integration (2026-12-16)
| Topic | Decision | Why |
|---|---|---|
| Transport | Cross-account `lambda:InvokeFunction` both ways, as planned. Each side's `integrations` function has a resource policy for exactly one role from the other account. The web API and import worker assume `HealthCallerRole`; healthagent's agent runtime assumes its `RecipeCallerRole`. The roles are **auto-named** (both pipelines deploy with `CAPABILITY_IAM`, which can't create named roles) and published as stack outputs; each account stores the other's ARNs in SSM (`/recipeagent/health/{function_arn,caller_role_arn}`, `/healthagent/recipes/{function_arn,caller_role_arn}`). `"none"` switches a side off | No API keys or shared secrets; no change to the bootstrap pipeline stacks |
| Contract | One JSON Schema file (`config/health_contract.json` here, `config/recipeagent_contract.json` there, identical) + a small validator (`contract.py`, same code both sides; no third-party dep). Every request and response is validated on both ends; each repo's twin is tested against it, and a test compares the two files when both repos are checked out | Typed, narrow ops; drift fails tests |
| Ops | `link.status`, `nutrition.estimate`, `meal.propose`, `saved_meal.propose` (recipe → health); `recipes.search` (health → recipe) | SPEC §9 |
| Who sees nutrition | Only people healthagent says are linked: their verified login email is a healthagent web login **and** they opted in there (`/health integrations enable recipes`). Cached on the person: 6 h if linked, 10 min if not | A login alone isn't consent |
| Nutrition | healthagent does all of it: code searches USDA per ingredient, a cheap model (Haiku 4.5, "recipe_matcher") only *chooses* the same food among candidates or none, code weighs it (stated grams, mass units, or that entry's own USDA household portions — never an assumed density; a count with no size uses medium with the small–large range), fills values with healthagent's usual sourcing rules, sums and divides by servings. Uncounted ingredients (no amount / no match / no weight) make every total partial. Cached by content there; here stored once per version, re-estimated after a correction changes ingredients or servings. Needs servings | The recipe app never does nutrition math or stores health data (SPEC §9) |
| Log as meal / Save as usual meal | Only proposals: healthagent posts Confirm/Discard in the person's #food-log (or lists it on its Today page) and logs nothing until they confirm. Requests carry an idempotency key from the browser, so a double tap is one proposal. A "meal" proposal can't be committed by the model, only by a button | SPEC §9 trust model |
| recipes.search | Word search over every cookbook the person is in: id, title, link, time, servings, tags, per-serving nutrition if already estimated. No ratings, feedback, preferences or other people | SPEC §9 |
| Limits | 60 estimates per person per day here; healthagent pays the model (~$0.002 each) and records it under the person | Abuse guard |
| Not in this phase | Slack card buttons for nutrition / Log as meal (web only for now) | Keep the first cut small |

## Phase 9 — Evals and the release gate (2026-12-17)
| Topic | Decision | Why |
|---|---|---|
| Harness | `evals/` (see its README): cases run in process through the real import, tagging and variation code on the in-memory twin; only model calls are real. Fetch, yt-dlp, ffmpeg and Transcribe come from the case's fixture; photos, handwritten cards and video frames are drawn with Pillow | Measures the code people use, not a copy; no AWS state |
| Dataset | 46 synthetic cases written for this repo (public): 6 JSON-LD pages, 5 plain pages, 8 text pastes, 4 multi-recipe, 6 photos, 3 handwritten cards, 6 videos (speech / caption / on-screen text / conflicts), 2 injection attempts, 4 tag and 4 variation cases. Real sources (owner photos, cards) go in S3 `evals/private/` with typed-out `truth_text`, never git | SPEC §12 asks for ~60 incl. real media; the synthetic set covers every category, private cases grow it |
| Grading | Code against the TRUE source text (we rendered it), not the model's transcription. Critical: unsupported `stated` values, invented amounts/ingredients/servings (incl. injected), a caption-vs-speech conflict resolved the wrong way, invalid step graph, unused ingredients, a recipe from a non-recipe. Metrics: SPEC §1 targets (≥ 95% ingredients exactly right, ≥ 85% table-valid) and the rest. The judge (pinned Opus 4.6) grades only variation quality | "Don't hallucinate" has to be checkable by code |
| Gate | CodeBuild runs the 10-case smoke set after the unit tests when the fingerprint (prompts, models.json, schema/tags/variations/imports/llm, eval code) changes. Errors and critical failures block the deploy; results to the artifact bucket and the ops channel (ops topic). The build role got Bedrock invoke on Anthropic models and `sns:Publish` on the ops topic (pipeline stack updated by hand, 2026-12-17) | Same pattern as healthagent; costs ~$0.40 only when something that matters changed. A transient model error (Opus 4.6 returns 429 under parallel load in this account) is retried twice with backoff before it counts |
| Baseline (2026-12-17) | Production (Opus 4.6 extractor + variations, Sonnet 4.6 tagger): full suite 46/46 after the fixes below; ingredients exactly right 100%, table-valid 100%, ~$0.04 per extraction, p50 8 s | |
| Fixes the evals found | (1) "Serves 2-3" came back as servings **2.5** (the model averaged): code now keeps a stated servings value only if it's a number in the source's servings text, else the first (lower) one; the prompt says so too. (2) With a °C-only source, a model returned its own °F conversion as `stated`: when only one of °F/°C appears in the source, code now computes the other (`derived`). Also: 54.5 °C is no longer truncated to 54. (3) "Maybe a bit more lemon next time" sometimes became a standing preference *prefers more lemon* — which would flag every lemon recipe as a conflict: the variation prompt now limits preferences to things to avoid or cut back | The model never does arithmetic; conflicts mean "contains" |
| A judgment call | A page with two JSON-LD recipes where one is a sauce for the other (W05) may come back as two recipes or one with the sauce as a component (the prompt's cake + frosting rule); both are accepted (`gold.alternatives`) | Both are faithful; the component form is arguably better to cook from |
| Model matrix (2026-12-17, 3 repeats where it mattered) | Sonnet 4.6 as extractor: ~30% cheaper but splits recipes wrongly (a sponge cake into two, a variation note into its own recipe) → keep Opus 4.6. Sonnet 4.6 for variations: cheaper but failed the judge's "still cookable" on the allergy case 2/12 → keep Opus 4.6. Haiku 4.5 as tagger: eligible (precision 1.0 vs 0.97, ~⅓ the cost) — **not switched**: the owner asked for the 4.6 models, and it saves ~$0.002 per recipe. Opus 5.5 / Mantle: still unavailable to this account | Change models only with results like these |

## UX pass (2026-12-17)
| Topic | Decision | Why |
|---|---|---|
| Findings | Reviewed every screen at phone (390 px) and desktop widths against a seeded local account. The biggest problems: on phones the top nav overflowed, so every page scrolled sideways; Home was a list of cookbook names with no way to add a recipe or see any; the sign-in page didn't say what the app does; recipes without a photo showed a flat grey block (and a broken image showed the browser's icon); the recipe page buried Cook / Grocery / Rate / Share among many equal-weight cards; the wide table was cut off on phones; "Feedback" in the nav read like "send us feedback" | |
| Shell | Brand mark + serif display type; top nav on desktop, bottom tab bar on phones (Home, Search, Inbox, Household); an **Add recipe** button on every page → `/add` (cookbook picker + import box; also the PWA share target). Sign out moved to Household. `/feedback` → `/inbox` (redirect kept) | One obvious primary action everywhere |
| Home | Greeting, Cook next (across cookbooks, a sideways strip on phones), Recently added, Cookbooks with a *New cookbook* tile. A brand-new account gets a welcome with the import box and three steps instead | The first screen should invite the first action |
| Recipe page | Bigger header with tags and an action bar (Cook, Grocery list, Rate, Share); list view by default on phones when the table has more than 3 columns; ratings + feedback in one "How was it?" card; cookbooks, tags, public link and delete folded into one section | Primary actions first, admin last |
| Details | Warm placeholder with the title's initial for recipes without a picture (also on load errors); drag-and-drop files onto the import box; ⌘/Ctrl-Enter imports; empty states say what to do next; count units pluralize ("4 cloves"); the grocery list's buttons say *Copy list* / *Send list…* so they aren't confused with sharing the recipe | |

## Grocery pickup — Metro Market cart (2026-12-17)

| Decision | Choice | Why |
|---|---|---|
| Store | Kroger's public API (Metro Market is a Kroger banner; one Kroger account works on metromarket.net). Store search lists Metro Market first, then Kroger's other chains nearby | The only supported way to put items in a Metro Market cart |
| Whose cart | Each person connects their own store account (authorization code on Kroger's page → refresh token on `PERSON#<pid>/KROGER`). One developer app serves everyone. The redirect lands on the SPA (`/connect/kroger`), which posts the code to the API under the person's own login — the caller is still always the JWT. `state` is single-use, 15 min, and only finishes for the person who started it | Keeps the "caller is the verified login" rule; no shared account |
| Picks | Code for now: the household's remembered product for that item, else the first in-stock pickup product naming every word of the item, else one naming its last word, else none (the person chooses). Search term drops "x or y" alternatives, parentheses and cuts ("lime wedges" → lime) | Live check on a curry at a Milwaukee Metro Market: 15 of 15 items found after those fixes; wrong-but-plausible picks remain (sweet vs yellow onion, beef patties for ground beef, candy bag for dark chocolate). That's the AI picker's job — next, with eval cases, after the cart is confirmed to land |
| How many | Code (`shopping.packs`): needed weight/volume ÷ pack size (the matching measure of "8 ct / 30.4 oz"), whole counts for cans/each, one for spices and parts (cloves), one bag for loose produce sold by weight; capped at 12 | The model never does arithmetic |
| Review | Nothing is added without the review screen: tick/untick, change product, change quantity, estimated total. Water and ice skipped; salt, pepper and oil start unticked; items checked off the grocery list are left out | Matching can't be perfect |
| Limits | The public API can add to a cart but not read it, so adding twice adds twice; checkout and payment stay on the store's site | Partner API needed to read carts |

## Grocery pickup — AI product picks (2026-12-17)

| Decision | Choice | Why |
|---|---|---|
| Confirmed | Items added through the API land in the person's Metro Market cart (checked by the owner on metromarket.net) | The open question from the first cut |
| Who picks | New `shopper` role: per recipe line, the store's in-stock pickup products (brand, description, size, price); the model answers a product number or 0 (none) and a few words. Code drops out-of-range answers, keeps the household's remembered picks (never sent to the model), and works out quantities. Model unavailable or over the spend cap → the code picks stand | Live, the code rules picked beef patties for ground beef and a candy bag for dark chocolate; the model picks bulk ground beef and a baking bar |
| Where it runs | The import worker (the only Lambda with Bedrock), invoked synchronously by the web API with a 20 s read timeout; in process locally and in tests | Keeps Bedrock out of the web API |
| Model | Haiku 4.5 (fallback Sonnet 4.6). Evals S01–S03 (14 lines: patties vs ground beef, candy vs baking chocolate, onion powder, Ro*Tel, hummus/pasta/snacks vs chickpeas, cheese wedge vs limes, saffron with no fit, and catalog text telling the model what to pick — critical) × 3: both 100% right, 0 forbidden; Haiku $0.002/list at 3.0 s p50, Sonnet $0.005 at 2.0 s | Same quality at 40% of the cost; the speed gap is a second on 9 runs |
| Gate | `shopping.py` and `prompts/shop.md` are in the smoke fingerprint; S03 (the adversarial one) is in `SMOKE` | Prompt or model changes re-run it before deploy |

## Daily report — spend and usage (2026-12-17)

| Decision | Choice | Why |
|---|---|---|
| Where | One Slack post a day in the ops channel, 13:00 UTC (`handlers/daily_report`, EventBridge Scheduler — the pipeline deploy role manages `scheduler:*`; an `events:` rule failed the first deploy) | The owner asked for daily cost reporting in Slack, by person, and to see whether people use the app |
| Spend | Two numbers side by side: AWS's bill from Cost Explorer (yesterday and month to date, AI models broken out, against the budget) and the app's own per-person estimate of model spend (`usage.py` — the numbers the daily caps already use) | Cost Explorer is the truth but can't say who; the estimate can. Cost Explorer lags up to a day and costs $0.01 a call — one call a day |
| Activity | Per person: spend yesterday / 7 days / month, days active of the last 7, imports, suggestions, carts sent (7 days), recipes (+ new this week), cookbooks owned and shared, last seen. Totals: people, new sign-ups, active yesterday and this week, recipes, cookbooks. People who did nothing this month are a count, not rows | Enough to see who uses it and what drives spend, in one screen |
| New tracking | `usage.seen(pid, "web" | "slack")`: one write per person, channel and day (web API requests and Slack actions); `carts` counter on grocery sends. Same 40-day TTL rows as the caps | "Last seen" didn't exist; no new tables |
| Privacy | Names only, never emails; only the ops channel. Family members without a login aren't counted as users | Logs stay id-only; the report is the owner's view |
| Snapshot | A scan of the data table once a day (on-demand, small) | No counters to keep in sync; the table is the truth |

## Cooked before + kitchen notes (2026-12-17)
- One log per recipe (`RECIPE#<rid> COOKED#<cid>`): "we cooked it" with a day, a note, or both. Logged by a person
  for their household; only the writer deletes. Notes follow rating visibility (household, fellow cookbook members,
  their families when shared) and never appear on public share links.
- "Cooked before" is per household: a logged cook, or anyone in the household rated the main version — you only rate
  what you've made, so existing ratings count from day one without a backfill.
- Listings and search read `ENTRY.cooked = {hid: last day}`, mirrored like ratings, so the `cooked=yes|no` filter
  costs no extra queries. Cook mode's last step offers "Mark as cooked".

## Recipe card download — PNG or PDF (2026-12-21)
- For people who won't open the site: the recipe card as a picture (to text) or a PDF (to email or print). Recipe
  page → *Cookbooks, tags & sharing* (any member, viewers too) and the public share page. *Share…* opens the phone's
  share sheet with the file (Web Share API); *Download* everywhere.
- Drawn on the server with Pillow (`card.py`, already in the deps layer), not in the browser: one renderer for the web
  and Slack's table PNG, no new web dependency, and the same file on every device.
- Content is exactly the public link's: title, credit and source, servings and times, photo, the table or the list,
  notes. Built only from `render.view` and `shares.public_source`, so ratings, names and kitchen notes can't reach it.
  It follows what's on screen: version, scale, units, table or list.
- Font: Inter (SIL OFL, `src/recipeagent/fonts/`). Pillow's built-in font has no `–`, `é` or `½`, so ranges like
  "1–2 tbsp" drew as boxes in Slack's table PNG too. Emoji are stripped (Inter has none).
- PDF: Letter pages at the card's width (a wide table scales down to fit), raster at 2×; blocks that don't fit start
  a new page, and a block taller than a page is cut between table rows or list lines. At most 12 pages.
- Photo: the stored cover, else the source page's image through the SSRF-safe fetcher (images only, 4 s timeout).
  A card over 4.3 MB drops the photo — Lambda responses cap at 6 MB and the file goes out base64.
