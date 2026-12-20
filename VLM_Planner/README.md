# VLM Planner

I use `bash VLM_Planner/plan.sh` from the project root to try Qwen3-VL with the live camera and MoveIt. It starts in preview mode. I confirm each motion individually in execution mode.

- [How I tested the conversational planner](../Docs/VLM_Planner_Docs/05_conversation.md)
- [How I run Qwen and what I tested](../Docs/VLM_Planner_Docs/03_qwen.md)
- [My first test without Qwen](../Docs/VLM_Planner_Docs/02_relative_motion.md)

## How I preview learned grasps in Foxglove

I run these commands from the project root. On the current volume I already have the checkpoints and Robotiq assets. On a new volume with the pick environment I run `bash VLM_Planner/setup.sh --grasps` once.

After starting the simulator and vision node I use a separate tmux window. This command skips it if it is already running.

```bash
tmux list-windows -t sim -F '#W' | grep -Fxq grasps || \
  tmux new-window -d -t sim: -n grasps -c "$PWD" 'bash cloud/start_task.sh grasps > /tmp/pick-grasps.log 2>&1'
```

I set the Foxglove 3D panel to `world`, enable `/object_detector/object_cloud` and `/grasp_candidates`, then ask `Where is the blue cube?` in the planner. I use the [SAM mask](../Docs/VLM_Planner_Docs/sam_integration.md) to check which object I am looking at. I can also trigger a read-only detection from another terminal.

```bash
source /opt/ros/jazzy/setup.bash
source classical/install/setup.bash
ros2 service call /detect_object ur5e_robotiq_perception/srv/DetectObject "{query: 'blue cube', dry_run: true}"
```

I draw the highest scoring pose in green and the other candidates in orange. Each outline shows the open fingers and approach axis. I check the scores with `tail /tmp/pick-grasps.log`. The markers show the last successful cloud for up to a minute. I request another detection after the scene changes.

On my first test I got 40 proposals each for the blue cube and yellow cylinder. I displayed six per object after ranking and removing similar poses. The jaw centres were close to the visible top surfaces, so I still need to check grasp depth. Green means highest score only. I haven't checked IK, table clearance or collisions for these poses.
