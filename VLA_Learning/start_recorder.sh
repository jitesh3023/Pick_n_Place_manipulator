#!/usr/bin/env bash
# Pod environment for recording with the existing LeRobot and ROS installations.
set -e
cd "$(dirname "$0")/.."
source /workspace/setup/env.sh
source /opt/ros/jazzy/setup.bash
source classical/install/setup.bash
export PYTHONPATH="/workspace/envs/recorder:$PYTHONPATH"
cd VLA_Learning
exec /workspace/envs/pick/bin/python -Bu -c '
# Recording uses plain task strings. Avoid loading the optional tokenizer
# from the pick environment, which requires a different huggingface-hub.
import lerobot.utils.import_utils as deps
deps._transformers_available = False
import sys
sys.path.append("..")  # shared cloud.task_cli simulator reset
import recorder
recorder.main()
' "$@"
