# 03 — Dataset collection

[Workflow](01_workflow.md)

## Step 1 — Read live object poses - GROUND TRUTH

The default Isaac scene publishes the five movable objects’ live poses on `/ground_truth/objects`. After launching the updated scene, run

```bash
source /opt/ros/jazzy/setup.bash
ros2 topic echo /ground_truth/objects --once
```

At startup, look for `child_frame_id: red_cube` and a translation near (0.500, −0.200, 0.025) m. Each transform includes a quaternion and a simulation timestamp.

The demonstrator will use this pose for planning and placement checks. SmolVLA will receive camera views, joint state and the instruction. This step records no episodes.

## Step 2 — Randomize all five objects - RANDOMIZATION

Use [randomize_object.py](../../VLA_Learning/randomize_object.py) from the repository root. Keep Isaac playing, the arm idle and the object released. Source ROS once per terminal.

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 VLA_Learning/randomize_object.py
```

Each run randomizes the red cube, blue cube, yellow cylinder, orange ball and purple block together. The recorder selects one target per batch. The other four objects provide visual distractions.

The script samples object centers within X = 0.24–0.71 m and Y = −0.45–0.165 m, at a horizontal distance of 0.30–0.74 m from the world origin. MTC checks grasp feasibility during planning. It reserves 50 mm around the red cube and 15 mm between other objects using their rectangular footprints. Isaac checks the full layout before moving any object. If no clear layout is found, the scene stays unchanged.

The printed coordinates are targets. Isaac clears velocities and releases the objects 10 mm above those targets. Use Step 1 to check settled poses. This step sends no arm commands and records no episodes.

## Step 3 — Run one autonomous red-cube transfer - SINGLE AUTONOMOUS TRANSFER

With Isaac playing and the motion and task windows running, leave the arm idle with the gripper open and empty. Run from the repository root. This immediately randomizes the scene and commands simulated motion.

```bash
source /opt/ros/jazzy/setup.bash
source classical/install/setup.bash
/usr/bin/python3 VLA_Learning/collect.py
```

1. [collect.py](../../VLA_Learning/collect.py) checks the gripper, randomizes all five objects and waits for the red cube to settle.
2. The Isaac-only `isaac_ground_truth red_cube` request on `/pick_place` reads a fresh world pose from `/ground_truth/objects`. MTC uses the known 50 mm cube size and generates the grasp. Depth still supplies the collision map and free bin location. Grounding DINO, Qwen and GraspGenX are skipped.
3. MTC picks up the red cube, releases it over the green bin and returns the arm home.

### Placement verification

After MTC reports success, `collect.py` requires all three checks to pass.

1. **Gripper open and empty.** `check_hand()` verifies that the absolute knuckle angle is below 0.02 rad and MoveIt reports no attached objects.
2. **Red cube settled.** `settled_cube()` reads fresh poses from `/ground_truth/objects`. The cube’s center must stay within 1 mm of a reference position for 0.25 simulated seconds.
3. **Red cube inside the green bin.** The settled center must fall within these world-coordinate bounds.
   - **X** — 0.415–0.685 m, allowing 25 mm for the cube’s half-width at either side wall.
   - **Y** — 0.285–0.455 m, allowing the same clearance at the front and back walls.
   - **Z** — 0.032–0.038 m, consistent with the cube resting on the bin floor.

The script exits after one attempt. A failed plan, execution or verification returns a nonzero exit code. Check Isaac before retrying, especially after a timeout. Use Step 4 to record verified transfers.

## Step 4 — Record successful episodes

With Isaac Sim, motion and task running, start with the arm idle and the gripper open and empty. From the repository root, run the recorder once.

```bash
bash VLA_Learning/start_recorder.sh blue_cube
```

Choose `blue_cube`, `yellow_cylinder`, `orange_ball`, `purple_block` or `red_cube`. Omitting the argument selects the red cube.

At **How many successful episodes?**, enter `50` and press Enter to start simulated motion. The first episode restores all five objects to their original Isaac positions and uses one interior slot in the batch. The recorder retries that layout until it succeeds or the run stops. For the remaining 49 episodes it randomizes all five objects. It stops after 50 successes, three consecutive discarded attempts or a fatal error.

For targets other than the red cube, the planner shuffles all valid 5 mm grid points on the visible bin floor after checking object size, wall clearance and occupancy. It can try up to four separated points if planning fails. The same point can be selected in different episodes. Red-cube runs keep the original placement preference.

Each new run creates a local dataset in `/workspace/recordings/ur5e_<target>_YYYYMMDD_HHMMSS`.

During Isaac collection, a slow `/get_planning_scene` read gets up to four attempts of 15 seconds each. These retries never resend motion or reset commands. If all four reads time out, recording stops and saved episodes remain available for resume.

For table clearing, OMPL uses 30% velocity and 25% acceleration scaling for the arm. The gripper uses 80% velocity and 60% acceleration scaling. Cartesian approach and retreat settings stay unchanged. Individual purple-block recordings retain the 0.12 OMPL cap and standard gripper settings. If MoveIt invalidates a path with code `-3`, the planner checks for a stationary arm, an open and empty gripper and an active Isaac wall guard. It refreshes the depth map and plans one collision-checked return home. A successful recovery discards the interrupted demonstration and counts toward the configured consecutive failure limit. Failed checks or recovery stop the batch.

After a successful transfer, the recorder waits up to one second for delayed messages at the end of the recording. It still rejects gaps in the synchronized samples.

### Empty the table

Run this command from the repository root with the updated task planner running.

```bash
bash VLA_Learning/start_recorder.sh empty_table
```

Enter the number of complete table clears to save. One episode contains five transfers under one instruction, such as “Clear the table.” The first episode uses the original layout. Later episodes randomize all five objects, using the first object in the shuffled order for the starting-region schedule.

Each attempt shuffles all five objects and moves them one at a time, once each. Before each placement, including the red cube, the planner randomly samples the visible, unoccupied bin floor on a 5 mm grid. It checks the object footprint, wall clearance and motion feasibility. If the first scan finds no usable floor space, the planner checks the open, empty gripper and Isaac guard, plans a collision-checked move home and scans again once. A second blocked scan stops the run. If no valid space remains on a later pick, the recorder discards the partial clear and retries with a new order. The arm prepares from home for the first pick. After each of the first four releases it lifts vertically, then moves horizontally toward world X = 0.50 m, Y = 0.10 m at the raised height to clear the overhead view. MoveIt collision-checks both movements. The next transfer uses a fresh depth scan from this pose. It returns home after the fifth release. The cameras, joint states and commands are recorded continuously, including the pauses for verification and planning. A guarded recovery can still return home and discard a failed attempt. The scene resets only between attempts.

After each release the recorder checks the gripper and all objects placed so far. It saves an episode only when all five are settled inside the bin and the recording passes synchronization checks. A failed attempt contributes no partial episode. Ten whole-table instructions are shuffled in cycles. These runs use `/workspace/recordings/ur5e_empty_table_YYYYMMDD_HHMMSS` and support the same `--resume` command below.

After a discarded partial clear, the planner checks whether the hand is still at the raised bin observation pose. If so, it plans the next first pick directly from there using the usual collision checks.

### Retry limit

The recorder stops after three consecutive discarded attempts by default. Add `--max-failures 10` to a new or resumed run to allow up to ten consecutive discards. Saving an episode resets the counter. By default, lost feedback, guard failures and uncertain execution stop collection immediately. Exiting the recorder leaves the pod running.

### Automatic reset during table clearing

Run the recorder in a separate terminal with the default Isaac scene and the managed `sim` tmux windows running. Use `--auto-reset` on a new or resumed `empty_table` run. For example, replace the path below with your dataset and enter the desired total including saved episodes.

```bash
bash VLA_Learning/start_recorder.sh --resume /workspace/recordings/ur5e_empty_table_20261231_175041 --max-failures 10 --auto-reset
```

This allows the recorder to discard the current scene and restart Isaac and its managed ROS windows without prompting. It handles a closed or occupied gripper (including at startup), failed transfer recovery and reported wall guard interruptions. After startup it waits for the clock, controllers and planning services, then rechecks the gripper and retries the whole unsaved episode. Each discard counts toward the failure limit. A failed restart stops recording. A third reset request without an intervening save also stops recording. Ctrl+C, missing joint feedback, unrecognized failures and dataset errors do not trigger resets.


### Resume an interrupted batch

Once the previous recorder has exited, use its dataset directory. Keep Isaac playing with the arm idle and the gripper open and empty.

```bash
bash VLA_Learning/start_recorder.sh --resume /workspace/recordings/ur5e_yellow_cylinder_20261230_210826
```

You can omit the object argument when using `--resume`. [recorder.py](../../VLA_Learning/recorder.py) checks whether the dataset folder name starts with `ur5e_<object>_` for any supported object. In this example, `ur5e_yellow_cylinder_20261230_210826` matches the prefix `ur5e_yellow_cylinder_`, so the recorder selects `yellow_cylinder`. The timestamp plays no part in the match.

Before recording, the recorder checks that the saved instructions belong to that object. It stops if the prefix is unrecognized, an explicitly supplied object conflicts with the folder name, or the saved instructions fail validation.

Enter the **final total**. With 39 saved, enter `50` to append 11 episodes starting at episode 40. A total at or below the saved count exits without recording. The recorder skips the original scene and uses the remaining instructions in the current cycle. Prior starting regions were never recorded, so the region mix after resuming a partial cycle is approximate.

### What gets saved

Samples use a 10 Hz simulation-time grid. Each stream contributes its nearest message within 18 ms of each sample time. LeRobot timestamps start at zero for each episode.

| Feature | ROS source | Contents |
|---|---|---|
| `observation.images.overhead` | `/camera/rgb` | 640 × 480 RGB video |
| `observation.images.wrist` | `/wrist_camera/rgb` | 640 × 480 RGB video |
| `observation.state` | `/joint_states` | Seven measured positions in radians |
| `action` | `/isaac_joint_commands` | Seven absolute position targets in radians |
| `task` | One instruction per episode | For example, “Lift the red cube and drop it in the bin.” |

For a single object, the recorder shuffles 50 paraphrases in `INSTRUCTIONS` and uses each once before reshuffling. A single run of 50 successful episodes covers all 50. Discarded attempts consume no instruction. Every frame in an episode shares the same wording. The text labels the demonstration after verification. MTC uses the selected target throughout the batch.

Both vectors use shoulder pan, shoulder lift, elbow, wrists 1–3 and left gripper knuckle, in that order. Ground-truth poses are used only for the expert and verification.

### Dependencies on a new volume

The current pod already has the recorder dependencies. On a matching Jazzy image with system PyTorch, torchvision and torchcodec, install the dataset dependencies once in a separate directory.

```bash
uv pip install --target /workspace/envs/recorder --no-deps lerobot==0.7.1
uv pip install --target /workspace/envs/recorder datasets==4.8.4 dill==0.3.8 multiprocess==0.70.16 'av>=15,<16' draccus gymnasium einops 'opencv-python-headless>=4.10,<4.15' safetensors termcolor 'numpy<2.6' 'pandas<3.2' pyarrow==21.0.0 'huggingface-hub>=1.31,<2' jsonlines
```
