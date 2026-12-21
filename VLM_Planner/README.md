# VLM Planner

I use `bash VLM_Planner/plan.sh` from the project root to try Qwen3-VL with the live camera and MoveIt. It starts in preview mode. I confirm each motion individually in execution mode.

- [How I tested the conversational planner](../Docs/VLM_Planner_Docs/05_conversation.md)
- [How I run Qwen and what I tested](../Docs/VLM_Planner_Docs/03_qwen.md)
- [My first test without Qwen](../Docs/VLM_Planner_Docs/02_relative_motion.md)

## How I preview learned grasps in Foxglove

I run these commands from the project root. On the current volume I already have the checkpoints and Robotiq assets. On a new volume with the pick environment I run `bash VLM_Planner/setup.sh --grasps` once.

After starting the simulator, MoveIt and vision node I use a separate tmux window. This command skips it if it is already running.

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

I turn on three MarkerArray topics in Foxglove.

| Topic | What I see |
| --- | --- |
| `/grasp_candidates` | Up to six distinct GraspGenX proposals in orange |
| `/grasp_candidates_valid` | Up to six poses that passed the MoveIt checks in green |
| `/grasp_selected` | The top ranked passing pose in blue |

If I only see orange, I check `tail /tmp/pick-grasps.log` for rejected poses or service errors. I request a fresh detection after the scene changes. The markers expire after a minute.

I check the last 6 cm of approach and the same path back with the fingers open. If the arm is holding something, I leave it alone and run the preview with an empty gripper in a separate scene. Blue means I have a candidate to inspect. To check the full trajectory I run this at the preview prompt with the task and grasps nodes running.

```text
preview> graspgenx pick the blue cube and place it on the table
```

For the default Isaac scene, I use `in the green bin`, `into the box` or `in the container`. The old `green pad` target also maps to the bin. The bin is fixed at (0.50, 0.355) m with a 22 × 19 cm opening. MoveIt reserves its volume up to the 9.5 cm rim. The object bottom starts about 4.5 cm above the rim at release. Isaac simulates the fall. I check the camera before another drop because the planner does not track fill level or objects sticking out above the rim.

The table uses the configured drop point. I use the `graspgenx` prefix to request a new detection and a complete MTC plan. I give MTC up to six screened poses from the same detection. The blue outline is the first choice. MTC can use another green pose if it finds a complete path. I include a move through home before approaching the object. If no pose passes, I try up to two more fresh object detections. I stop after three empty results. I never retry motion automatically. Ordinary pick commands still use the classical grasp generator.

If MoveIt reports an attachment, I exclude it in the preview scene only. For execution I start with the gripper open and empty. I switch to `execute` and type the command again.

```text
preview> execute
execute> graspgenx pick the blue cube and place it in the green bin
Execute this step in Isaac Sim? [y/N]
```

I enter `y` to authorize the entire simulated pick and place. This runs a fresh detection and plan, so the pose can change from the preview. I check the lift and final placement on `/camera/rgb` because a completed trajectory alone cannot tell me whether the cube moved.
