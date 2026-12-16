"""Import worker Lambda, invoked asynchronously with one of:
  {"import_job": id}                     run an import job (web API or Slack)
  {"autotag": {"rid", "cbid", "pid"}}    tag a recipe for a cookbook it was just added to
  {"variation": {"rid", "propid"}}       draft a suggested variation (feedback or a house preference)
  {"nutrition": {"rid", "n", "pid"}}     ask healthagent for a version's nutrition (domain/nutrition.py)

Separate from the web API because media imports need ffmpeg, more memory, /tmp space and up to 15 minutes, and
because model calls belong here (the web API has no Bedrock access). Async invocations are retried by Lambda on
errors; run() only acts on a job still "queued", autotag skips person-tagged entries and draft() only acts on a
suggestion still "drafting", so retries are safe.
"""

from __future__ import annotations

from recipeagent import imports
from recipeagent.domain import nutrition, tags, variations


def handler(event, _context):
    if "autotag" in event:
        a = event["autotag"]
        return {"tags": tags.autotag(a["rid"], a["cbid"], a["pid"])}
    if "nutrition" in event:
        x = event["nutrition"]
        return nutrition.run(x["rid"], int(x["n"]), x["pid"])
    if "variation" in event:
        v = event["variation"]
        return variations.draft(v["rid"], v["propid"])
    return imports.run(event["import_job"])
