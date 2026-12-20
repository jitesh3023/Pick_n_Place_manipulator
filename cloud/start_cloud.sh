#!/usr/bin/env bash
# Run the Isaac Sim scene headless on the pod and expose its ROS 2 topics to Foxglove on port 8765.
# Usage: bash cloud/start_cloud.sh [--usd /path/to/scene.usd]
set -e
PORT=8765
REPO="$(cd "$(dirname "$0")/.." && pwd)"
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp

if ss -ltn | grep -q ":$PORT "; then
    echo "=== Foxglove bridge already listening on :$PORT ==="
else
    (source /opt/ros/jazzy/setup.bash
     ros2 launch foxglove_bridge foxglove_bridge_launch.xml port:=$PORT > /tmp/foxglove.log 2>&1 &)
    echo "=== Foxglove bridge started on :$PORT (log: /tmp/foxglove.log) ==="
fi

# Isaac Sim uses its bundled ROS 2 Jazzy libs; do not source /opt/ros here.
source /workspace/setup/env.sh
source /workspace/envs/isaacsim/bin/activate
export ROS_DISTRO=jazzy
export LD_LIBRARY_PATH=$LD_LIBRARY_PATH:$(find "$VIRTUAL_ENV" -type d -path "*ros2*/jazzy/lib" 2>/dev/null | head -1)

cd "$REPO"
python cloud/run_scene.py "$@" 2>&1 | tee /tmp/scene.log | grep --line-buffered -E "===|sim time|Error"
