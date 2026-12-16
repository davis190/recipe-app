"""Video: duration (ffprobe) and still frames for on-screen text (ffmpeg). Binaries come from the ffmpeg layer
(/opt/bin) in Lambda, or PATH locally. Frames are spread evenly through the video (recipe reels put each step's
text on screen for a few seconds), at most MAX_FRAMES, 640 px wide JPEGs.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

from recipeagent.domain.errors import Invalid

MAX_SECONDS = 600
MAX_FRAMES = 16


def _bin(name: str) -> str:
    for p in (f"/opt/bin/{name}", shutil.which(name)):
        if p and os.path.exists(p):
            return p
    raise RuntimeError(f"{name} not available")


def duration(path: str) -> float:
    out = subprocess.run(  # noqa: S603
        [_bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        capture_output=True, timeout=60, check=False)
    try:
        return float(json.loads(out.stdout)["format"]["duration"])
    except (ValueError, KeyError, TypeError):
        raise Invalid("I couldn't read that video.") from None


def check(path: str) -> float:
    d = duration(path)
    if d > MAX_SECONDS:
        raise Invalid(f"That video is {int(d // 60)} minutes long; I can read up to {MAX_SECONDS // 60}.")
    return d


def frames(path: str, seconds: float, n: int = MAX_FRAMES) -> list[bytes]:
    """Evenly spaced stills (JPEG bytes), skipping the very first/last moments."""
    n = max(1, min(n, int(seconds // 1.5) or 1))
    step = seconds / (n + 1)
    out: list[bytes] = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(1, n + 1):
            dst = os.path.join(tmp, f"f{i:02d}.jpg")
            subprocess.run(  # noqa: S603
                [_bin("ffmpeg"), "-v", "error", "-ss", f"{step * i:.2f}", "-i", path, "-frames:v", "1",
                 "-vf", "scale=640:-2", "-q:v", "4", "-y", dst], capture_output=True, timeout=60, check=False)
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                with open(dst, "rb") as f:
                    out.append(f.read())
    return out
