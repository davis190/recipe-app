#!/usr/bin/env bash
# Build the arm64 / Python 3.13 deps layer from prebuilt wheels so it works on any build host.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=.build/layer/python
rm -rf .build/layer && mkdir -p "$OUT"
"${PYTHON:-python3}" -m pip install --quiet --no-compile \
  --platform manylinux_2_28_aarch64 --platform manylinux2014_aarch64 --implementation cp --python-version 3.13 \
  --only-binary=:all: --target "$OUT" -r infra/requirements-layer.txt
# The Lambda runtime ships boto3/botocore; don't carry a second copy.
rm -rf "$OUT"/boto3 "$OUT"/boto3-* "$OUT"/botocore "$OUT"/botocore-* "$OUT"/s3transfer "$OUT"/s3transfer-* \
       "$OUT"/jmespath "$OUT"/jmespath-* "$OUT"/dateutil "$OUT"/python_dateutil-* "$OUT"/urllib3 "$OUT"/urllib3-* \
       "$OUT"/six.py "$OUT"/six-*
echo "layer built: $(du -sh .build/layer | cut -f1)"
