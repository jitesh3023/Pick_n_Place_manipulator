#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/../classical"
source /workspace/setup/env.sh
source /opt/ros/jazzy/setup.bash
source install/setup.bash
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
case "$1" in
  grasps)
    export GRASPGENX_ROOT=/workspace/tools/GraspGenX
    export GRASPGENX_CHECKPOINT_DIR="$GRASPGENX_ROOT/ext/graspgenx_checkpoints"
    export GRASPGENX_GRIPPER_CFG_DIR="$GRASPGENX_ROOT/ext/gripper_descriptions"
    export PYTHONPATH="$GRASPGENX_ROOT:/workspace/envs/grasp-deps:$PYTHONPATH"
    exec /workspace/envs/pick/bin/python -Bu ../VLM_Planner/grasp_preview.py ;;
  cli) exec /usr/bin/python3 ../cloud/task_cli.py --ros ;;
  motion) exec ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac rviz:=false ;;
  vision) export PICK_VLM="${PICK_VLM:-IDEA-Research/grounding-dino-tiny}"
          exec ros2 launch ur5e_robotiq_perception perception.launch.py python:=/workspace/envs/pick/bin/python ;;
  task) export PYTHONPATH="$PWD/../VLM_Planner:$PYTHONPATH"
        export PICK_SCREEN_PYTHON="${PICK_SCREEN_PYTHON:-/workspace/envs/pick/bin/python}"
        exec ros2 launch ur5e_robotiq_pick_place pick_place.launch.py sim:=isaac ;;
  plan|execute)
    only=true
    if [[ $1 == execute ]]; then only=false; fi
    exec ros2 service call /pick_place ur5e_robotiq_pick_place/srv/PickPlace "{instruction: 'pick the red cube and place it in the green bin', plan_only: $only}" ;;
  *) echo 'Use grasps, motion, vision, task, plan or execute' >&2; exit 2 ;;
esac
