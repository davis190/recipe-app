# recipeagent — Developer Guide

Recipe agent: import recipes from anywhere into one structured format (tabular steps, tags, per-person ratings,
variations). Web at recipes.claytondavis.dev (Google sign-in, open sign-up); Slack bot (`slack/manifest.yaml`). Product spec:
`docs/SPEC.md`. Decisions: `docs/DECISIONS.md`. Sister project (same stack): `../cholesterol-app` (healthagent).

## The repo is public — no AWS account ids in git
Templates use `${AWS::AccountId}`; the cert ARN and other ids live in SSM or are passed at bootstrap. Local
values (profile, ids) are in the gitignored `.env.local`: `set -a; source .env.local; set +a`. Before committing:
`git grep -nE '[0-9]{12}'` must be empty. Never commit secrets, Slack ids or real people's emails (tests use
`@example.test`).

## Layout
- `src/recipeagent/`
  - `domain/` — deterministic rules, no model: `people.py` (people, logins, households, attach-login, merge),
    `cookbooks.py` (cookbooks, roles, sharing, invites, show_family_ratings), `access.py` (role checks),
    `ids.py`, `errors.py` (DomainError → HTTP status), `recipes.py` (recipes in several cookbooks, versions,
    corrections), `tags.py` (tags per cookbook, the AI tagger's rules, cook next), `ratings.py` (ratings +
    who sees them), `cooked.py` (cooked-it log + kitchen notes; "cooked before" per household), `variations.py` (feedback, suggested variations as diffs applied by code, versions, pin, inbox),
    `preferences.py` (house preferences + conflicts), `grocery.py` (grocery list + check-offs), `shopping.py` (online grocery cart: store link, product picks — the `shopper` model chooses among the store's products, code checks it — packs to buy, add for pickup), `shares.py` (public
    share links), `nutrition.py` (healthagent nutrition per version, Log as meal — who sees it), `search.py` (word search + filters), `dedupe.py` (looks-like-the-same-dish), `schema.py` (extraction JSON schema + `normalize`: grounding, provenance, derived values, review
    list), `table.py` (tabular layout from the step graph), `units.py` (all unit math), `render.py` (display view)
  - `card.py` (the recipe card as PNG / PDF, and Slack's table PNG; Pillow + bundled Inter font in `fonts/`), `imports.py` (import jobs: Source → extract → normalize → save + keep media), `ingest/` (`fetch.py`
    SSRF-safe fetch, `html.py` JSON-LD + readable text, `media.py` uploads + type checks, `pdf.py`, `video.py`
    ffmpeg stills, `transcribe.py`, `social.py` yt-dlp), `blobs.py` (S3 + in-memory twin), `llm.py` (Claude on Bedrock, structured output, fallbacks; `FAKE` in tests),
    `usage.py` (daily limits + per-person daily counters: spend estimate, imports, carts, active), `reports.py` (the daily ops report: spend by person, AWS bill via Cost Explorer, who's using it — names, never emails), `kroger.py` (Kroger API — Metro Market and Kroger's other stores: stores, products, cart add; `FAKE` in tests), `health.py` (healthagent client: assume role → cross-account invoke; `FAKE` in tests),
    `contract.py` + `config/health_contract.json` (the shared healthagent contract — identical file in both repos), `config/models.json` (the only place model ids live), `prompts/` (extract, tag, variation, shop)
  - `slack/` — `api.py` (Web API client; `FAKE` in tests), `verify.py`, `links.py` (Slack user ↔ person by email,
    channel ↔ cookbook), `blocks.py` (cards), `notify.py` (import results → thread)
  - `handlers/` — Lambda entry points: `web_api` (routes listed in its docstring), `import_worker` (import jobs,
    autotagging and suggested variations — the only Lambda with Bedrock; ffmpeg layer, 15 min), `slack_ingress` (verify + ack + enqueue), `slack_worker` (messages, buttons,
    `/recipe`), `ops_notifier` (SNS → Slack ops channel), `daily_report` (13:00 UTC schedule → ops channel; invoke with `{"today": "yyyy-mm-dd"}` to rerun), `integrations` (healthagent's calls: recipes.search; no HTTP route), `cognito_google` (custom
    resource: Google IdP from SSM), `site_deployer` (custom resource: publish the SPA zip)
  - `db.py` — DynamoDB + identical in-memory twin (`put_new`, `put_if_revision`, `update_if` are the only
    concurrency primitives); `settings.py` — env vars
- `web/` — React + Vite + TS SPA; Cognito hosted login with PKCE (`src/lib/auth.ts`), API at same-origin `/api`
- `infra/` — `template.yaml` (SAM app), `pipeline.yaml` (bootstrap once), `buildspec.yml`, `build_layer.sh`
  (Python deps), `build_ffmpeg_layer.sh` (pinned static ffmpeg)
- `evals/` — model evals + the deploy gate (README there): `cases.py` (synthetic sources + gold), `fixtures.py`
  (render pages / photos / cards / video frames), `grade.py` (code checks), `run.py` (suites, matrix, gate)
- `tests/` — pytest, no AWS

## Workflow
- Setup: `uv venv -p 3.13 --python-preference only-managed .venv && uv pip install -p .venv -e '.[dev]'`
- Check: `.venv/bin/ruff check src tests evals && .venv/bin/pytest -q && (cd web && npm run build)`
- Evals (real models; `.env.local` credentials): `.venv/bin/python -m evals.run --suite smoke|full|matrix`.
  Run `full` before changing a prompt, `config/models.json`, the extraction schema or how model input is built;
  CI runs `smoke` as a gate when those change.
- Deploy: push to `main` on `davis190/recipe-app` → CodePipeline `recipeagent` → stack `recipeagent-prod`.
  Never `sam deploy` by hand. Git remote uses the `github.com-davis190` SSH alias.
- AWS CLI: `AWS_PROFILE` / `AWS_REGION` from `.env.local`.

## Rules
- The caller is always the verified JWT login (`web_api.caller` → `people.sign_in`), never a request field. The one
  exception is `GET /api/public/*` (share links, `web_api.PUBLIC`): no caller, and nothing personal in the response.
  healthagent's calls (`handlers/integrations`) come over IAM and assert a verified email; they get no ratings,
  feedback or preferences. Change `config/health_contract.json` only together with the healthagent repo's copy.
- Non-members get 404 for a cookbook (don't reveal it exists); members without the role get 403.
- Every rule lives in `domain/`; handlers only parse, call, and map errors. Add a test with each rule.
- Logs carry route, status, duration and ids only — no emails, names or recipe content.
- The model never does arithmetic or decides provenance on its own: units, scaling, totals, metric values,
  grounding checks and the table layout are code. Nothing missing from the source is filled with a guess.
- Bedrock structured outputs: ≤ 16 union-typed fields per schema (use 0 / "" for absent), and the extraction
  schema fails with thinking on (grammar too large). See DECISIONS "Phase 2".
- Live model check: `set -a; source .env.local; set +a` then call `llm.structured(...)` — see DECISIONS for which
  models this account can use.
- Change a role's model only with eval results (`--suite matrix`, `--repeats 3`) noted in DECISIONS. Eval cases are
  synthetic (the repo is public); real sources go in S3 `evals/private/`. Fix a wrong check, don't drop a case.
- Keep idle cost near zero: no always-on compute, no VPC/NAT.

## Bootstrap (one time, done 2026-12-15 unless noted)
1. SSM `/recipeagent/site/cert_arn` (String) = the ACM cert ARN.
2. Pipeline stack (ConnectionArn = the `davis190-gh` CodeConnection in this account):
   `aws cloudformation deploy --stack-name recipeagent-pipeline --template-file infra/pipeline.yaml
   --capabilities CAPABILITY_IAM --parameter-overrides ConnectionArn=<arn>`. The first run creates `recipeagent-prod`.
3. DNS (external): CNAME `recipes`, `recipe`, `cookbook` → stack output `SiteDistributionDomain`.
4. Google OAuth client (Google Cloud console, Web application): JS origin `https://<WebAuthDomain>`, redirect
   `https://<WebAuthDomain>/oauth2/idpresponse`. Then SSM SecureStrings `/recipeagent/web/google_client_id` and
   `/recipeagent/google-oauth` = `{"client_secret": "…"}`, and re-run the pipeline — the build turns Google on.
5. Slack app: create from `slack/manifest.yaml`, install to the workspace, then SSM SecureStrings
   `/recipeagent/slack/bot_token` (xoxb-…) and `/recipeagent/slack/signing_secret`, then
   `python scripts/slack_setup.py --ops-channel <channel id>` (saves `slack/team_id` and `slack/ops_channel`).
   In Slack: `/invite @recipes` to a channel and `/recipe link <cookbook>`; DMs work without linking.
6. healthagent (done 2026-12-16): SSM Strings `/recipeagent/health/function_arn` (healthagent stack output
   `IntegrationsFunctionArn`) and `/recipeagent/health/caller_role_arn` (its output `SearchCallerRoleArn`); `none`
   turns a side off. The health account stores ours (`IntegrationsFunctionArn`, `HealthCallerRoleOutput`) under
   `/healthagent/recipes/`. People opt in there: `/health integrations enable recipes`.
7. Eval gate (done 2026-12-17): the pipeline stack's build role may invoke Anthropic models on Bedrock and publish to
   `recipeagent-prod-ops` — re-run step 2's `aws cloudformation deploy` after changing `infra/pipeline.yaml`.
8. Grocery pickup (done 2026-12-17): a Kroger developer app (developer.kroger.com — one app serves every user; scopes
   product.compact, cart.basic:write, profile.compact; redirect `https://recipes.claytondavis.dev/connect/kroger`), then
   SSM SecureString `/recipeagent/kroger-oauth` = `{"client_id": …, "client_secret": …}`. Without it the cart button is hidden.

## Bugs & ideas (App Hub feedback)
When asked "any bugs to fix?", "what's on the list?" or similar: read this app's open items from DynamoDB
`apphub-feedback` in this app's own AWS account (us-east-1). Items: `pk` = `recipeagent`, `sk` = id (`FB-XXXXXX`), `text`,
`status` (open | done | wontfix), `source`, `context` (Slack thread messages, page), `files` (keys in
`s3://apphub-feedback-<account>/recipeagent/<id>/`). They come from "@recipes log this bug …" (or "… log a feature …") in Slack — the whole thread when in one, else the message, with files — the web footer's "Report a problem or idea", and App Hub. Use the profile from `.env.local` (`set -a; source .env.local; set +a`). Bugs and ideas aren't split: decide when fixing.
- List open: `aws dynamodb query --table-name apphub-feedback --key-condition-expression "pk = :a" --filter-expression "#s = :o" --expression-attribute-names '{"#s":"status"}' --expression-attribute-values '{":a":{"S":"recipeagent"},":o":{"S":"open"}}' --profile "$AWS_PROFILE"`
- Files: `aws s3 cp s3://apphub-feedback-<account>/recipeagent/<id>/ . --recursive --profile "$AWS_PROFILE"`
- After the fix is pushed: `aws dynamodb update-item --table-name apphub-feedback --key '{"pk":{"S":"recipeagent"},"sk":{"S":"FB-XXXXXX"}}' --update-expression "SET #s = :d, note = :n, updated_at = :t" --expression-attribute-names '{"#s":"status"}' --expression-attribute-values '{":d":{"S":"done"},":n":{"S":"<commit sha>: <what changed>"},":t":{"S":"<ISO time>"}}' --profile "$AWS_PROFILE"`
  (`wontfix` + a note for ones you decide against). Everyone's list, across apps: https://hub.claytondavis.dev/feedback
