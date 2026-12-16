"""S3 media storage (data bucket) with an in-memory twin for tests.

Layout:
  uploads/<pid>/<uuid>.<ext>   browser uploads (presigned POST); expire after 3 days
  media/<rid>/<n>.<ext>        a recipe's source media (photos, PDF, video, video frames); kept with the recipe
  transcripts/<job>.json       Amazon Transcribe output; expire after 3 days
"""

from __future__ import annotations

import functools

from recipeagent.settings import get_settings

URL_TTL_S = 3600

_mem: dict[str, tuple[bytes, str]] = {}


def _aws() -> bool:
    return bool(get_settings().data_bucket)


@functools.cache
def _s3():
    import boto3
    from botocore.config import Config

    return boto3.client("s3", config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))


def bucket() -> str:
    return get_settings().data_bucket or "local-bucket"


def put(key: str, body: bytes, content_type: str) -> None:
    if _aws():
        _s3().put_object(Bucket=bucket(), Key=key, Body=body, ContentType=content_type)
    else:
        _mem[key] = (body, content_type)


def get(key: str) -> tuple[bytes, str]:
    if _aws():
        o = _s3().get_object(Bucket=bucket(), Key=key)
        return o["Body"].read(), o.get("ContentType", "")
    if key not in _mem:
        raise KeyError(key)
    return _mem[key]


def head(key: str) -> tuple[int, str] | None:
    """(size, content type) or None if missing."""
    if _aws():
        try:
            o = _s3().head_object(Bucket=bucket(), Key=key)
        except _s3().exceptions.ClientError:
            return None
        return o["ContentLength"], o.get("ContentType", "")
    if key not in _mem:
        return None
    return len(_mem[key][0]), _mem[key][1]


def copy(src: str, dst: str) -> None:
    if _aws():
        _s3().copy_object(Bucket=bucket(), Key=dst, CopySource={"Bucket": bucket(), "Key": src})
    else:
        _mem[dst] = _mem[src]


def delete_prefix(prefix: str) -> None:
    if _aws():
        pages = _s3().get_paginator("list_objects_v2").paginate(Bucket=bucket(), Prefix=prefix)
        for page in pages:
            keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if keys:
                _s3().delete_objects(Bucket=bucket(), Delete={"Objects": keys})
    else:
        for k in [k for k in _mem if k.startswith(prefix)]:
            del _mem[k]


def download_to(key: str, path: str) -> None:
    if _aws():
        _s3().download_file(bucket(), key, path)
    else:
        with open(path, "wb") as f:
            f.write(_mem[key][0])


def upload_from(path: str, key: str, content_type: str) -> None:
    if _aws():
        _s3().upload_file(path, bucket(), key, ExtraArgs={"ContentType": content_type})
    else:
        with open(path, "rb") as f:
            _mem[key] = (f.read(), content_type)


def url(key: str | None) -> str | None:
    """Short-lived GET URL for showing media in the browser."""
    if not key:
        return None
    if _aws():
        return _s3().generate_presigned_url("get_object", Params={"Bucket": bucket(), "Key": key},
                                            ExpiresIn=URL_TTL_S)
    return f"https://local-bucket.test/{key}"


def presign_post(key: str, content_type: str, max_bytes: int) -> dict:
    """Browser upload straight to S3: exact key and content type, bounded size."""
    if not _aws():
        return {"url": "https://local-bucket.test/", "fields": {"key": key, "Content-Type": content_type}}
    return _s3().generate_presigned_post(
        Bucket=bucket(), Key=key, Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]], ExpiresIn=900)


def reset_memory() -> None:
    _mem.clear()
