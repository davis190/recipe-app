"""CloudFormation custom resource: publish the built web app (a zip in the artifact bucket) to the site bucket.

Properties: SourceBucket, SourceKey (changes every build → an Update), SiteBucket, DistributionId, Config (written
as /config.json). index.html and config.json are no-cache; hashed assets are immutable. Old assets are left in
place (cheap, and an open tab can still load them). Deleting the stack doesn't touch the bucket's contents.
"""

from __future__ import annotations

import io
import json
import logging
import mimetypes
import time
import urllib.request
import zipfile

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)
NO_CACHE = {"index.html", "config.json", "manifest.webmanifest", "sw.js"}


def _respond(event: dict, status: str, reason: str = "", physical_id: str | None = None,
             data: dict | None = None) -> None:
    body = json.dumps({"Status": status, "Reason": reason[:500] or status,
                       "PhysicalResourceId": physical_id or event.get("PhysicalResourceId") or "site-content",
                       "StackId": event["StackId"], "RequestId": event["RequestId"],
                       "LogicalResourceId": event["LogicalResourceId"], "Data": data or {}}).encode()
    url = event["ResponseURL"]
    if not url.startswith("https://"):
        raise ValueError("CloudFormation response URL must be https")
    req = urllib.request.Request(url, data=body, method="PUT",  # noqa: S310 — https checked above
                                 headers={"content-type": "", "content-length": str(len(body))})
    urllib.request.urlopen(req, timeout=30).read()  # noqa: S310 — the pre-signed CloudFormation callback URL


def publish(props: dict, s3=None, cloudfront=None) -> int:
    s3 = s3 or boto3.client("s3")
    cloudfront = cloudfront or boto3.client("cloudfront")
    blob = s3.get_object(Bucket=props["SourceBucket"], Key=props["SourceKey"])["Body"].read()
    n = 0
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for info in z.infolist():
            if info.is_dir() or info.filename.startswith(("/", "..")) or ".." in info.filename.split("/"):
                continue
            name = info.filename
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            cache = "no-cache" if name.split("/")[-1] in NO_CACHE else "public,max-age=31536000,immutable"
            s3.put_object(Bucket=props["SiteBucket"], Key=name, Body=z.read(info), ContentType=ctype,
                          CacheControl=cache)
            n += 1
    s3.put_object(Bucket=props["SiteBucket"], Key="config.json", Body=json.dumps(props.get("Config") or {}).encode(),
                  ContentType="application/json", CacheControl="no-cache")
    cloudfront.create_invalidation(DistributionId=props["DistributionId"], InvalidationBatch={
        "Paths": {"Quantity": 3, "Items": ["/index.html", "/config.json", "/"]},
        "CallerReference": f"site-{int(time.time() * 1000)}"})
    return n


def handler(event, _context):
    try:
        if event["RequestType"] in ("Create", "Update"):
            n = publish(event["ResourceProperties"])
            log.info(json.dumps({"event": "site_published", "files": n}))
        _respond(event, "SUCCESS", physical_id="site-content")
    except Exception as e:
        log.exception("site publish failed")
        _respond(event, "FAILED", f"{type(e).__name__}: {e}")
