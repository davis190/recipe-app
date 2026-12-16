"""Social video links (Instagram, TikTok, YouTube, Facebook, Pinterest) via yt-dlp: post metadata (caption,
creator, date) and the video file.

These platforms often refuse requests from cloud servers or require a login. Then we keep whatever metadata we
got (the caption alone often holds the whole recipe) and, if there's nothing usable, ask the person to upload
the video or a screen recording instead (SPEC §6).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

log = logging.getLogger()
FAKE = None              # tests: function(url, tmpdir) -> Post
MAX_BYTES = 250 * 1024 * 1024


class Unavailable(Exception):
    """User-facing: the platform wouldn't give us the post."""


@dataclass
class Post:
    url: str
    platform: str
    caption: str = ""
    title: str = ""
    creator_name: str | None = None
    creator_handle: str | None = None
    posted_at: str | None = None
    thumbnail: str | None = None
    duration: float | None = None
    video_path: str | None = None
    notes: list[str] = field(default_factory=list)


def fetch(url: str, platform: str, tmpdir: str) -> Post:
    if FAKE is not None:
        return FAKE(url, tmpdir)
    import yt_dlp

    base = {"quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": 20, "cachedir": False,
            "outtmpl": os.path.join(tmpdir, "video.%(ext)s"), "max_filesize": MAX_BYTES,
            # one progressive file: no merging step (keeps ffmpeg out of yt-dlp)
            "format": "best[height<=720][vcodec!=none][acodec!=none]/best[vcodec!=none][acodec!=none]/best"}
    info = None
    try:
        with yt_dlp.YoutubeDL(base | {"skip_download": True}) as y:
            info = y.extract_info(url, download=False)
    except Exception as e:  # yt-dlp raises many types; the message is safe to classify, not to show
        log.info(f"social metadata failed: {type(e).__name__}")
        raise Unavailable(_why(platform)) from None
    post = Post(url=info.get("webpage_url") or url, platform=platform,
                caption=(info.get("description") or "").strip(), title=(info.get("title") or "").strip(),
                creator_name=info.get("uploader") or info.get("channel") or info.get("creator"),
                creator_handle=info.get("uploader_id") or info.get("channel_id"),
                posted_at=_date(info.get("upload_date")), thumbnail=info.get("thumbnail"),
                duration=info.get("duration"))
    if post.duration and post.duration > 600:
        post.notes.append("video longer than 10 minutes: used the caption only")
        return post
    try:
        with yt_dlp.YoutubeDL(base) as y:
            y.download([post.url])
        files = [f for f in os.listdir(tmpdir) if f.startswith("video.")]
        if files:
            post.video_path = os.path.join(tmpdir, files[0])
    except Exception as e:
        log.info(f"social download failed: {type(e).__name__}")
        post.notes.append("couldn't download the video: used the caption only")
    return post


def _date(d: str | None) -> str | None:
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if d and len(d) == 8 and d.isdigit() else None


def _why(platform: str) -> str:
    return (f"{platform.title()} wouldn't let me open that post (it may need a login or block servers). "
            "Upload the video or a screen recording instead, or paste the caption.")
