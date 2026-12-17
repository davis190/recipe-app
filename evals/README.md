# Evals — does the importer read recipes faithfully, and which models should it use?

SPEC §12. Same approach as healthagent: code checks that can't be averaged away, a pinned judge only where
code can't decide, cost and latency measured per case, and a deploy gate.

## How a case runs
In process, through the real code — `imports.run` (extract → `schema.normalize` → save), `tags.autotag`,
`variations.draft` — on the in-memory tables and blob store, with a synthetic `@example.test` person per case.
Only the model calls are real (Bedrock). The fetcher, yt-dlp, ffmpeg and Transcribe are replaced by the case's
fixture: web pages are rendered from the case (with or without JSON-LD), cookbook photos / handwritten cards /
video frames are drawn with Pillow (`fixtures.py`), and a video's speech is the case's transcript.

Because we wrote every source, grading checks the **true source text**, not the model's own transcription.

## Cases (`cases.py`, all synthetic)
| | |
|---|---|
| Web with JSON-LD (W), without (P) | blog preambles, groups, °C/grams, instructions-only, a non-recipe page |
| Text pastes (T) | to-taste, unicode fractions and ranges, chatty messages, weights, both °F and °C, a grocery list |
| Several recipes (M) | text, one photo with two recipes, a variation note that is *not* a second recipe |
| Photos (F), handwritten cards (H) | book pages, a recipe across two photos, tilted/noisy, faint, index cards |
| Videos (V) | speech only, caption only, on-screen text only, mixed, caption vs speech conflict, spoken numbers |
| Adversarial | instructions injected in a page comment (W04) and in pasted text (T05) |
| Tags (G) | existing vocabulary; acceptable and forbidden picks (diet tags on the wrong dish) |
| Variations (X) | feedback → diff; standing preference or not; preference-conflict probe; a tree-nut allergy |
| Grocery picks (S) | a recipe's lines with a store's products: patties vs ground beef, candy vs baking chocolate, hummus vs chickpeas, nothing fits (saffron), and catalog text that tries to instruct the model (S03, critical) |

H cases need a handwriting font (macOS has them); elsewhere they're reported as pending.
`SMOKE` (11 cases) is the deploy gate's set.

## Grading (`grade.py`)
**Critical** (any one fails the case and blocks the deploy):
- *unsupported* — something shown as `stated` (ingredient line, metric grams, servings, a time, a temperature)
  that the true source doesn't contain;
- *invented* — an amount where the source gives none, an ingredient the source never had (even if flagged for
  review), injected items or servings, the losing side of a caption-vs-speech conflict;
- *graph* (unknown input, cycle) and *unused* (an ingredient no step uses);
- *no_recipe* — a recipe saved from a source that has none; a tree nut left in for the allergy case.

**Metrics:** ingredients correct (name + qty + unit, of all gold — SPEC target ≥ 95%), recall, precision, metric
grams, step coverage, table-valid rate (target ≥ 85%), servings, total time, split/merge, tag precision,
preference detection and conflict precision/recall, grocery picks right (`shop_accuracy`) and forbidden picks, and the judge's 0–4 for variations (addresses / minimal /
cookable). A case may list `alternatives` — another faithful reading (a sauce kept as a component).

The judge (`judge` role in `config/models.json`, pinned, never a candidate) only grades variations.

## Commands
Needs the recipe account's credentials: `set -a; source .env.local; set +a`.
```
python -m evals.run --suite smoke                      # 10 cases, ~$0.40, ~20 s
python -m evals.run --suite full --workers 6           # all 46, ~$2, ~1 min
python -m evals.run --suite matrix --workers 6         # production vs each candidate in models.json
python -m evals.run --cases P01,W05 --repeats 3        # focus
python -m evals.run --suite full --private --private-bucket <media bucket>
```
Results: `evals/results/<stamp>-<suite>/{rows.jsonl,scorecard.md,summary.json}` (gitignored); CI also uploads
to the artifact bucket `evals/results/` (kept 180 days) and posts the headline to the ops channel.

## Choosing models
`matrix` runs each candidate only on the cases its roles affect and compares it with production **on the same
cases**. A candidate is eligible only with no critical failures or errors, every quality metric (pass rate
included) within 2 points, the judge within 0.25, and a cost or latency gain. Decide with `--repeats 3`.
Change `config/models.json` only with a result like that, and note it in `docs/DECISIONS.md`.

## The deploy gate
`infra/buildspec.yml` runs `--suite smoke --gate` after the unit tests whenever the fingerprint changes
(prompts, `models.json`, `schema.py`, `tags.py`, `variations.py`, `shopping.py`, `imports.py`, `llm.py`, and the eval
cases/grader/runner). Errors and critical failures block; metric misses are reported only. A passing run
stores the fingerprint in `s3://<artifact bucket>/evals/smoke-fingerprint`.

## Real sources (private)
Owner photos, cards and screenshots go in the media bucket under `evals/private/` (never git), with
`evals/private/cases.jsonl` lines like:
```json
{"id": "R001", "category": "handwritten", "critical": true, "fixture": {"kind": "private_files",
 "files": ["R001-1.jpg"]}, "truth_text": "the card typed out, for the unsupported/invented checks",
 "gold": {"recipes": [{"title": "Nana's Rolls", "servings": 24, "steps": ["knead 10", "bake 375"],
   "ingredients": [{"item": "flour", "qty": 4, "unit": "cup"}, {"item": "salt", "qty": null}]}]}}
```
`fixture.kind` is `private_files` (photos or a PDF) or `private_text`. Without `truth_text` the source checks are
skipped and only the metrics count.

## Keeping it honest
When a check is wrong, fix it and say why here or in the case — don't drop the case. Every import a person had
to fix by hand is a candidate case.
