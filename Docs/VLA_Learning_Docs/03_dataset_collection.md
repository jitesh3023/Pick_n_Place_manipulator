# 03 — Dataset collection

[Workflow](01_workflow.md)

## Step 1 — Read the red cube pose

The default Isaac scene publishes the live pose of `/World/red_cube` on `/ground_truth/objects`. After launching the updated scene, run

```bash
source /opt/ros/jazzy/setup.bash
ros2 topic echo /ground_truth/objects --once
```

At startup, expect a translation near (0.500, −0.200, 0.025) m. Each transform includes a quaternion and a simulation timestamp.

The demonstrator will use this pose for planning and placement checks. SmolVLA will receive camera views, joint state and the instruction. This step records no episodes.
