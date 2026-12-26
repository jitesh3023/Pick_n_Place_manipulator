#!/bin/bash
set -e
cd "$(dirname "$0")"
source /workspace/setup/env.sh
source /opt/ros/jazzy/setup.bash
source ../classical/install/setup.bash
export PYTHONPATH=/workspace/envs/vlm-deps:$PYTHONPATH
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_PROGRESS_BARS=1
exec /workspace/envs/pick/bin/python -Bu planner.py "$@"
