# recipeagent — Developer Guide

Recipe agent: import recipes from anywhere into one structured format (tabular steps, tags, per-person ratings,
variations). Web at recipes.claytondavis.dev (Google sign-in, open sign-up); Slack bot later. Product spec:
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
    `ids.py`, `errors.py` (DomainError → HTTP status)
  - `handlers/` — Lambda entry points: `web_api` (routes listed in its docstring), `cognito_google` (custom
    resource: Google IdP from SSM), `site_deployer` (custom resource: publish the SPA zip)
  - `db.py` — DynamoDB + identical in-memory twin (`put_new`, `put_if_revision`, `update_if` are the only
    concurrency primitives); `settings.py` — env vars
- `web/` — React + Vite + TS SPA; Cognito hosted login with PKCE (`src/lib/auth.ts`), API at same-origin `/api`
- `infra/` — `template.yaml` (SAM app), `pipeline.yaml` (bootstrap once), `buildspec.yml`
- `tests/` — pytest, no AWS

## Workflow
- Setup: `uv venv -p 3.13 --python-preference only-managed .venv && uv pip install -p .venv -e '.[dev]'`
- Check: `.venv/bin/ruff check src tests && .venv/bin/pytest -q && (cd web && npm run build)`
- Deploy: push to `main` on `davis190/recipe-app` → CodePipeline `recipeagent` → stack `recipeagent-prod`.
  Never `sam deploy` by hand. Git remote uses the `github.com-davis190` SSH alias.
- AWS CLI: `AWS_PROFILE` / `AWS_REGION` from `.env.local`.

## Rules
- The caller is always the verified JWT login (`web_api.caller` → `people.sign_in`), never a request field.
- Non-members get 404 for a cookbook (don't reveal it exists); members without the role get 403.
- Every rule lives in `domain/`; handlers only parse, call, and map errors. Add a test with each rule.
- Logs carry route, status, duration and ids only — no emails, names or recipe content.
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
5. Optional: SSM `/recipeagent/ops/alert_email` (String) → budget/alarm emails (confirm the SNS subscription).
