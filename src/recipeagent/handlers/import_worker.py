"""Import worker Lambda: runs one import job (invoked asynchronously by the web API with {"import_job": id}).

Separate from the web API because media imports need ffmpeg, more memory, /tmp space and up to 15 minutes.
Async invocations are retried by Lambda on errors; run() only acts on a job still "queued", so a retry is safe.
"""

from __future__ import annotations

from recipeagent import imports


def handler(event, _context):
    return imports.run(event["import_job"])
