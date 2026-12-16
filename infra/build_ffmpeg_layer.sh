#!/usr/bin/env bash
# ffmpeg + ffprobe (static, arm64) for the import worker, pinned by version and sha256 (GPLv3 build).
set -euo pipefail
cd "$(dirname "$0")/.."
URL=https://johnvansickle.com/ffmpeg/old-releases/ffmpeg-6.0.1-arm64-static.tar.xz
SHA=7dbd8e2f47bd83de591b9d6ea70e67d32d9aa97e7d47ae402b60c2fe3fd4d0ab
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 3 -o "$TMP/ff.tar.xz" "$URL"
if command -v sha256sum >/dev/null; then echo "$SHA  $TMP/ff.tar.xz" | sha256sum -c -; else echo "$SHA  $TMP/ff.tar.xz" | shasum -a 256 -c -; fi
tar -xJf "$TMP/ff.tar.xz" -C "$TMP"
rm -rf .build/ffmpeg && mkdir -p .build/ffmpeg/bin
cp "$TMP"/ffmpeg-*/ffmpeg "$TMP"/ffmpeg-*/ffprobe .build/ffmpeg/bin/
cp "$TMP"/ffmpeg-*/GPLv3.txt .build/ffmpeg/
chmod +x .build/ffmpeg/bin/*
echo "ffmpeg layer built: $(du -sh .build/ffmpeg | cut -f1)"
