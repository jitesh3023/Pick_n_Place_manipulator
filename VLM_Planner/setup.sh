#!/bin/bash
# One-time additions to the existing RunPod network volume.
set -e
cd "$(dirname "$0")"
source /workspace/setup/env.sh
python_bin=/workspace/envs/pick/bin/python
if [[ ${1:-} == --grasps ]]; then
  root=/workspace/tools/GraspGenX
  rev=16349a5c5d5cea1da6c3b0541d60c8312f0b0db6
  if [[ ! -d "$root/.git" ]]; then
    git clone https://github.com/NVlabs/GraspGenX.git "$root"
    git -C "$root" checkout --detach "$rev"
  fi
  [[ $(git -C "$root" rev-parse HEAD) == "$rev" ]] || {
    echo "Expected GraspGenX $rev. Existing checkout left unchanged." >&2
    exit 1
  }
  uv pip install --python "$python_bin" --target /workspace/envs/grasp-deps --no-deps \
    scipy==1.15.3 trimesh==4.5.3 diffusers==0.43.0 omegaconf==2.4.0 addict==2.4.0 \
    antlr4-python3-runtime==4.9.3 importlib_metadata==10.2.0 zipp==4.1.2 regex==2026.12.19
  cd "$root"
  "$python_bin" -B - <<'PYTHON'
from huggingface_hub import snapshot_download
snapshot_download("adithyamurali/GraspGenXModel", local_dir="ext/graspgenx_checkpoints",
                  allow_patterns=["release/*"])
snapshot_download("adithyamurali/gripper_descriptions", repo_type="dataset",
                  local_dir="ext/gripper_descriptions",
                  allow_patterns=["gripper_descriptions/assets/x_grippers/robotiq_2f_85/*", "LICENSE_ASSETS"])
PYTHON
  exit 0
fi
"$python_bin" -m pip install --target /workspace/envs/vlm-deps --no-deps \
  accelerate==1.16.0 bitsandbytes==0.51.0
"$python_bin" -B - <<'PY'
from huggingface_hub import snapshot_download
from planner import MODEL, REV
snapshot_download(MODEL, revision=REV, max_workers=3,
                  allow_patterns=["*.json","*.safetensors","*.txt","*.jinja"])
PY
