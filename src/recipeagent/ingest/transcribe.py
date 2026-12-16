"""Speech → text with Amazon Transcribe (media already in the data bucket). Polls until done (short videos take
well under a minute); the worker Lambda's timeout bounds the wait. Videos with only music give an empty
transcript, which is fine — the caption and on-screen text still carry the recipe.
"""

from __future__ import annotations

import json
import time

from recipeagent import blobs

FAKE = None          # tests: function(media_key) -> str
POLL_S = 4
MAX_WAIT_S = 480


def transcribe(media_key: str, job_name: str) -> str:
    if FAKE is not None:
        return FAKE(media_key)
    if not blobs._aws():
        return ""
    import boto3

    tr = boto3.client("transcribe")
    out_key = f"transcripts/{job_name}.json"
    tr.start_transcription_job(
        TranscriptionJobName=job_name, Media={"MediaFileUri": f"s3://{blobs.bucket()}/{media_key}"},
        IdentifyLanguage=True, LanguageOptions=["en-US", "en-GB", "es-US", "es-ES", "fr-FR", "it-IT", "de-DE"],
        OutputBucketName=blobs.bucket(), OutputKey=out_key)
    deadline = time.time() + MAX_WAIT_S
    while time.time() < deadline:
        st = tr.get_transcription_job(TranscriptionJobName=job_name)["TranscriptionJob"]["TranscriptionJobStatus"]
        if st == "COMPLETED":
            data, _ = blobs.get(out_key)
            results = json.loads(data).get("results", {})
            return " ".join(t.get("transcript", "") for t in results.get("transcripts", [])).strip()
        if st == "FAILED":
            return ""
        time.sleep(POLL_S)
    return ""
