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

To restore all five starting poses, run

```bash
/usr/bin/python3 VLA_Learning/randomize_object.py --reset
```

The script samples object centers within X = 0.30–0.68 m and Y = −0.32–0.09 m. It reserves 50 mm around the red cube and 15 mm between other objects using their rectangular footprints. Isaac checks the full layout before moving any object. If no clear layout is found, the scene stays unchanged.

The printed coordinates are targets. Isaac clears velocities and releases the objects 10 mm above those targets. Use Step 1 to check settled poses. This step sends no arm commands and records no episodes.
