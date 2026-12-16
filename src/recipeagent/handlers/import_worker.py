"""Import worker Lambda, invoked asynchronously with one of:
  {"import_job": id}                     run an import job (web API or Slack)
  {"autotag": {"rid", "cbid", "pid"}}    tag a recipe for a cookbook it was just added to

Separate from the web API because media imports need ffmpeg, more memory, /tmp space and up to 15 minutes, and
because model calls belong here (the web API has no Bedrock access). Async invocations are retried by Lambda on
errors; run() only acts on a job still "queued" and autotag skips person-tagged entries, so retries are safe.
"""

from __future__ import annotations

from recipeagent import imports
from recipeagent.domain import tags


def handler(event, _context):
    if "autotag" in event:
        a = event["autotag"]
        return {"tags": tags.autotag(a["rid"], a["cbid"], a["pid"])}
    return imports.run(event["import_job"])
