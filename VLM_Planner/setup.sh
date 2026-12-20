#!/bin/bash
# One-time additions to the existing RunPod network volume.
set -e
cd "$(dirname "$0")"
source /workspace/setup/env.sh
python_bin=/workspace/envs/pick/bin/python
"$python_bin" -m pip install --target /workspace/envs/vlm-deps --no-deps \
  accelerate==1.16.0 bitsandbytes==0.51.0
"$python_bin" -B - <<'PY'
from huggingface_hub import snapshot_download
from planner import MODEL, REV
snapshot_download(MODEL, revision=REV, max_workers=3,
                  allow_patterns=["*.json","*.safetensors","*.txt","*.jinja"])
PY
