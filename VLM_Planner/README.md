# VLM Planner

I use `bash VLM_Planner/plan.sh` from the project root to try Qwen3-VL with the live camera and MoveIt. Choose **1** or press Enter for MTC, or choose **2** for GraspGenX. The session starts in preview mode. Type `grasp` to switch without restarting. The selection applies to preview and execution.

In execute mode, `empty the table into the bin` and `empty the bin` ask for one confirmation per goal. The planner verifies each transfer before continuing automatically. Preview plans only the first transfer.

Try `pick the orange sphere and place it in the green bin` with either generator. MTC asks separately before holding and placing. GraspGenX requires a full pick and place and asks once for the whole trajectory. Use MTC for a standalone hold. Passing commands as shell arguments skips the menu and keeps MTC as the default.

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

For the default Isaac scene, I use `in the green bin`, `into the box` or `in the container`. The old `green pad` target also maps to the bin. The bin is fixed at (0.55, 0.37) m with a 32 × 22 cm opening, 1 cm walls and a 9.5 cm rim. The task uses a fresh overhead depth cloud before each bin placement and reserves the bin up to the higher of the rim and visible contents. It releases the object about 4.5 cm above this height. Check the camera after each drop because objects may roll or bounce.

The table uses the configured drop point. I use the `graspgenx` prefix to request a new detection and a complete MTC plan. I give MTC up to six screened poses from the same detection. The blue outline is the first choice. MTC can use another green pose if it finds a complete path. I include a move through home before approaching the object. If no pose passes, I try up to two more fresh object detections. I stop after three empty results. I never retry motion automatically. The explicit `graspgenx` prefix also works for a single command when MTC is selected.

If MoveIt reports an attachment, I exclude it in the preview scene only. For execution I start with the gripper open and empty. I switch to `execute` and type the command again.

```text
preview> execute
execute> graspgenx pick the blue cube and place it in the green bin
Execute this step in Isaac Sim? [y/N]
```

I enter `y` to authorize the entire simulated pick and place. This runs a fresh detection and plan, so the pose can change from the preview. I check the lift and final placement on `/camera/rgb` because a completed trajectory alone cannot tell me whether the cube moved.

### Fresh depth before GraspGenX planning

With an open, empty hand in Isaac Sim, the task service clears the OctoMap once per GraspGenX request. It waits up to 12 seconds for a newer filtered depth cloud and checks that MoveIt has map data before detection. A preview with an attached object leaves the live map alone. Execution runs these checks after confirmation and plans again.

For tabletop objects the grasp node requests 256 proposals and screens up to 48 distinct candidates, prioritizing approaches within about 32 degrees of vertical from above. The same collision and IK checks apply. A failed batch can trigger another detection, up to three in total. No motion is automatically retried.

### Automatic bin placement and corners

Use `pick the yellow cylinder and place it anywhere in the green bin` or simply `place it in the green bin` when holding it. In the default Isaac scene, the planner selects a visible floor patch that fits the object's footprint. It treats occluded floor as unavailable and stops if no suitable patch is visible. It does not rearrange existing stacks.

Use `pick the yellow cylinder and place it at top left corner of the green bin` or, when already holding an object, `place it in the top left corner of the green bin`. The four corners follow the default overhead camera. A named corner restricts the search to that quadrant. Use the general bin command to allow any quadrant.

### Orange sphere in Isaac Sim

For the 61 mm orange ball, the tabletop detector fits the center from depth.
The gripper closes toward 0.34 rad. In interactive execution the planner checks
the knuckle after a hold and again when you confirm placement. A reading near
0.34 rad can indicate empty fingers even when MoveIt reports an attachment.
Verify contact in the camera before confirming placement. The ball has its own
friction and solver settings in the Isaac scene.

### Retrieval from the green bin

Select 1 (MTC) or 2 (GraspGenX) and try `pick the pink cuboid from the green bin and place it on the table` in preview.
Include “from the green bin” so the detector uses the bin floor and the planner
checks the walls and nearby contents. The planner checks the configured table
spot first, then other visible clear spots. Execution replans after confirmation.

For this retrieval command both modes plan the full transfer and ask once
before execution. If the arm blocks the bin after placement, use `home` with
an empty gripper in execute mode, confirm the move, then retry the retrieval.
A preview of home alone leaves the arm in the camera view.
