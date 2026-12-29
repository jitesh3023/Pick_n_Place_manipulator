# 03 — Dataset collection

[Workflow](01_workflow.md)

## Step 1 — Read live object poses

The default Isaac scene publishes the five movable objects’ live poses on `/ground_truth/objects`. After launching the updated scene, run

```bash
source /opt/ros/jazzy/setup.bash
ros2 topic echo /ground_truth/objects --once
```

At startup, look for `child_frame_id: red_cube` and a translation near (0.500, −0.200, 0.025) m. Each transform includes a quaternion and a simulation timestamp.

The demonstrator will use this pose for planning and placement checks. SmolVLA will receive camera views, joint state and the instruction. This step records no episodes.

## Step 2 — Randomize all five objects

Use [randomize_object.py](../../VLA_Learning/randomize_object.py) from the repository root. Keep Isaac playing, the arm idle and the object released. Source ROS once per terminal.

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 VLA_Learning/randomize_object.py
```

Each run randomizes the red cube, blue cube, yellow cylinder, orange ball and purple block together. The first planned episodes will target only the red cube. The other four objects provide visual distractions.

The script samples object centers within X = 0.30–0.68 m and Y = −0.32–0.09 m. It reserves 50 mm around the red cube and 15 mm between other objects using their rectangular footprints. Isaac checks the full layout before moving any object. If no clear layout is found, the scene stays unchanged.

The printed coordinates are targets. Isaac clears velocities and releases the objects 10 mm above those targets. Use Step 1 to check settled poses. This step sends no arm commands and records no episodes.

## Step 3 — Run one autonomous red-cube transfer

With Isaac playing and the motion and task windows running, leave the arm idle with the gripper open and empty. Run from the repository root. This immediately randomizes the scene and commands simulated motion.

```bash
source /opt/ros/jazzy/setup.bash
source classical/install/setup.bash
/usr/bin/python3 VLA_Learning/collect.py
```

1. [collect.py](../../VLA_Learning/collect.py) checks the gripper, randomizes all five objects and waits for the red cube to settle.
2. The Isaac-only `isaac_ground_truth red_cube` request on `/pick_place` reads a fresh world pose from `/ground_truth/objects`. MTC uses the known 50 mm cube size and generates the grasp. Depth still supplies the collision map and free bin location. Grounding DINO, Qwen and GraspGenX are skipped.
3. MTC picks, releases and returns home. The script checks the gripper again and verifies the cube using fresh simulator poses. The center must stay within 1 mm of a reference position for 0.25 simulated seconds, inside the bin with a 25 mm wall margin and at 35 ± 3 mm above world zero.

The script exits after one attempt. A failed plan, execution or verification returns a nonzero exit code. Check Isaac before retrying, especially after a timeout. Recording starts in a later step.
