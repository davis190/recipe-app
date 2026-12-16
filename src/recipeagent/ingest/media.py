"""Uploaded files: allowed types and sizes, presigned uploads, and verifying what actually arrived.

A browser asks for upload slots (POST /api/uploads), PUTs each file straight to S3, then starts an import with
the keys. Keys are always under uploads/<pid>/, so a person can only import their own uploads. Content is
checked by its magic bytes, never by the name or the declared type alone.
"""

from __future__ import annotations

import uuid

from recipeagent import blobs
from recipeagent.domain.errors import Invalid

MB = 1024 * 1024
TYPES = {
    "image/jpeg": ("image", "jpg", 15 * MB),
    "image/png": ("image", "png", 15 * MB),
    "image/webp": ("image", "webp", 15 * MB),
    "image/gif": ("image", "gif", 15 * MB),
    "application/pdf": ("pdf", "pdf", 30 * MB),
    "video/mp4": ("video", "mp4", 250 * MB),
    "video/quicktime": ("video", "mov", 250 * MB),
    "video/webm": ("video", "webm", 250 * MB),
}
MAX_IMAGES = 10


def kind_of(content_type: str) -> str | None:
    t = TYPES.get((content_type or "").split(";")[0].strip().lower())
    return t[0] if t else None


def sniff(data: bytes) -> str | None:
    """The real type from the first bytes (None if not one we accept)."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:5] == b"%PDF-":
        return "application/pdf"
    if data[4:8] == b"ftyp":
        return "video/quicktime" if data[8:10] == b"qt" else "video/mp4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    return None


def plan(files: list[dict]) -> str:
    """Validate a batch: up to 10 photos, or one PDF, or one video. Returns the batch kind."""
    if not files:
        raise Invalid("Choose at least one file.")
    kinds = []
    for f in files:
        ct = (f.get("type") or "").lower()
        if ct not in TYPES:
            raise Invalid(f"{f.get('name') or 'That file'} isn't a photo, PDF or video I can read.")
        kind, _, cap = TYPES[ct]
        if not isinstance(f.get("size"), int) or not 0 < f["size"] <= cap:
            raise Invalid(f"{f.get('name') or 'That file'} is too large (max {cap // MB} MB).")
        kinds.append(kind)
    if set(kinds) == {"image"}:
        if len(kinds) > MAX_IMAGES:
            raise Invalid(f"Up to {MAX_IMAGES} photos at a time.")
        return "images"
    if len(kinds) == 1:
        return kinds[0]
    raise Invalid("Send photos together, or one PDF, or one video — not a mix.")


def presign(pid: str, files: list[dict]) -> list[dict]:
    plan(files)
    out = []
    for f in files:
        ct = f["type"].lower()
        _, ext, cap = TYPES[ct]
        key = f"uploads/{pid}/{uuid.uuid4().hex}.{ext}"
        out.append({"key": key, "name": f.get("name"), **blobs.presign_post(key, ct, cap)})
    return out


def verify(pid: str, keys: list[str]) -> tuple[str, list[dict]]:
    """Check uploaded objects: owned by `pid`, present, real type matches. → (batch kind, [{key, type, kind}])."""
    if not keys or len(keys) > MAX_IMAGES or len(set(keys)) != len(keys):
        raise Invalid("Upload between 1 and 10 files.")
    items = []
    for k in keys:
        if not isinstance(k, str) or not k.startswith(f"uploads/{pid}/") or ".." in k:
            raise Invalid("That upload doesn't belong to you.")
        h = blobs.head(k)
        if not h:
            raise Invalid("An upload didn't finish. Try again.")
        size, _ = h
        real = sniff(_first_bytes(k))
        if not real:
            raise Invalid("One of the files isn't a photo, PDF or video I can read.")
        items.append({"key": k, "type": real, "kind": TYPES[real][0], "size": size})
    batch = plan([{"type": i["type"], "size": i["size"], "name": i["key"]} for i in items])
    return batch, items


def _first_bytes(key: str) -> bytes:
    if blobs._aws():
        o = blobs._s3().get_object(Bucket=blobs.bucket(), Key=key, Range="bytes=0-63")
        return o["Body"].read()
    return blobs.get(key)[0][:64]
