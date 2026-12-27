# 02 — Control the robot

[Workflow](01_workflow.md)

**Goal:** Use the keyboard to pick up the red cube and place it in the green bin with the UR5e and Robotiq 2F-85 in Isaac Sim.

## Operator view

Use a dedicated Foxglove layout with just two Image panels. Select `/camera/rgb/compressed` and `/wrist_camera/rgb/compressed`. Teleop starts the feeds automatically if needed.

If the cameras lag, pause keyboard input. Close 3D and Raw Messages panels that subscribe to point clouds. Even one `/camera/depth_pcl` subscription can delay both images on the same connection. Leave the simulator and MoveIt depth streams running.

Check the active bridge subscriptions and outgoing queue on the pod.

```bash
ros2 node info /foxglove_bridge | sed -n '/Subscribers:/,/Publishers:/p'
ss -tn sport = :8765
```

For teleoperation, check that neither depth cloud appears in the bridge subscriptions and that `Send-Q` regularly drains. Reconnect Foxglove if old frames are still arriving. Confirm the view is current before moving the robot.

To keep both topics available between keyboard sessions, start this command first in a separate terminal or tmux window and leave it running.

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 VLA_Learning/teleop.py --cameras-only
```

This mode publishes images only. The keyboard session reuses the running feeds. Use the overhead view to position the arm over the cube and the wrist view to align the fingers.

## Step 1 — Start live keyboard control

Start Isaac Sim and the motion stack. Use a dedicated simulation ROS environment with no other process commanding the arm. From the repository root, run

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 VLA_Learning/teleop.py
```

**Movement keys send commands immediately after validation.** At `Ready`, tap one key without Enter and wait for the next `Ready`. The terminal can repeat a held key.

Fine steps are now the default. Existing commands with `--fine` still work.

| Keys | Request per press |
| --- | --- |
| W / S | +Y / −Y by 5 mm in the world frame |
| A / D | −X / +X by 5 mm |
| R / F | Raise / lower by 5 mm |
| Q / E | Rotate +2° / −2° about world Z |
| O / C | Open / close by 0.05 rad at the knuckle, limited to 0–0.70 rad |
| I / K | Elbow −0.05 / +0.05 rad |
| J / L | Wrist 2 −0.05 / +0.05 rad |
| Space | Discard a pending step or request cancellation of the active step |
| X | Exit |

## Step 2 — Check movement in free space

With clearance above the tool, tap **R** once. Compare `Current XYZ`, `Target XYZ` and `Measured XYZ`. Z should increase by roughly 0.005 m. Check for drift before continuing. The printed check time measures keyboard input to dispatch, excluding controller execution and video delay. Each new step uses fresh measured joints. Translation preserves the current tool orientation.

A rejected step sends no goal. At the nearly straight startup pose, W/S and Q/E may fail inverse kinematics or exceed the 0.15 rad joint change limit. Space requests cancellation through the controller and cannot guarantee an immediate stop. Check Isaac if the session reports a timeout or an unknown result.

### When W/S or yaw fails

With a straight wrist or elbow, a tiny tool movement can require a large joint rotation. In clear space, adjust one joint at a time with I/K or J/L and retry the original key. These keys change tool position and orientation, and can move the tip several centimetres. Check both views after each tap. The same joint limit and sampled collision checks apply.

## Control loop

```mermaid
flowchart TD
    A[Operator watches both cameras] --> B[Keyboard input]
    B -->|Arm movement| C[Inverse kinematics converts tool motion to six joint targets]
    B -->|Finger movement| D[Update the gripper joint target]
    C --> E{Feedback fresh and motion within limits?}
    D --> E
    E -->|Yes| F[ros2_control arm or gripper controller]
    E -->|No| G[Reject or request cancellation]
    B -->|Space| G
    F --> H[Isaac Sim]
    H -->|Camera images| A
    H -->|Measured joint positions| C
```

MoveIt provides forward and inverse kinematics and checks sampled joint states against the planning scene. The arm adds the calculated joint change to the current controller reference to account for steady tracking error. The script checks both the measured-to-target and measured-to-command paths at intervals of at most 0.01 rad. Sampling can miss collisions between samples or with objects absent from the scene.

Each accepted step uses a 0.6 s trajectory on `arm_controller` or `gripper_controller`. The script requests cancellation if joint timestamps stop advancing for a second or execution exceeds 20 seconds of wall time.

## If every key stops working

Check `tail -n 15 /tmp/scene.log`. A `WALL GUARD STOP` pauses Isaac and freezes joint feedback. The log identifies the contact. Exit teleoperation and restart the scene and motion stack together to clear pending controller goals. This resets the arm and objects. Restart teleoperation after the guard is active and joint feedback resumes.

If only `/isaac_joint_commands` is missing, check the motion window. An IK rejection applies to the requested pose and does not indicate a simulator stop.
