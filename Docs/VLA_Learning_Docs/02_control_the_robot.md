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

**Starting keyboard control automatically moves the arm home.** Start Isaac Sim and the motion stack with an empty gripper and a clear workspace. Use a dedicated simulation ROS environment with no other process commanding the arm. From the repository root, run

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 VLA_Learning/teleop.py
```

From the straight reset pose, MoveIt plans a lift to clear the bin before folding the elbow. Both segments must pass validation before motion. From other poses, MoveIt plans directly to the UR5e `home` pose. The gripper points down near world XYZ (0.492, 0.133, 0.338) m. Homing leaves the finger opening unchanged. If all six arm joints are already within 0.02 rad of home, the script skips the move.

Wait for `Ready`. Space requests cancellation during homing. A cancelled or failed home ends the session. The camera-only command never homes the arm.

**Movement keys send commands immediately after validation.** At `Ready`, tap one key without Enter and wait for the next `Ready`. The terminal can repeat a held key.

### Tune the keyboard

Edit `CONTROLS` near the top of [teleop.py](../../VLA_Learning/teleop.py). Each row gives the decrease key, increase key, normal step, fine step and unit. Edit the two step values in the indicated unit. `STEP_SECONDS` sets the duration of a keyboard step independently of homing.

Restart teleop to load edits. The terminal prints the active settings. Add `--fine` to the launch command for smaller steps. Restarting keyboard control also runs the home check.

### What each key does

Press **?** at `Ready` to show the active controls. To read the default guide without starting the robot, run `/usr/bin/python3 VLA_Learning/teleop.py --help`.

Directions follow the overhead camera. Rotation is about the vertical world axis as seen from above.

| Key and action | Opposite key and action | Normal | Fine |
|---|---|---:|---:|
| A moves left | D moves right | 20 mm | 5 mm |
| S moves toward the bottom of the image | W moves toward the top | 20 mm | 5 mm |
| F lowers the gripper | R raises the gripper | 20 mm | 5 mm |
| E rotates clockwise | Q rotates counterclockwise | 5° | 2° |
| O opens the fingers | C closes the fingers | 0.10 rad | 0.05 rad |
| I decreases the elbow angle | K increases the elbow angle | 0.10 rad | 0.05 rad |
| J decreases the wrist 2 angle | L increases the wrist 2 angle | 0.10 rad | 0.05 rad |

**Space** requests cancellation of the current movement. **X** exits teleoperation. Gripper targets stay within 0–0.70 rad.

## Step 2 — Check movement in free space

With clearance above the tool, tap **R** once. Watch the camera views and wait for `Ready` before continuing. The `Ready` prompt clears while a step runs and returns on the same line after success. The script still checks fresh joint feedback after each move.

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

By default, each accepted step uses a 0.6 s trajectory on `arm_controller` or `gripper_controller`. The script requests cancellation if joint timestamps stop advancing for a second or execution exceeds 20 seconds of wall time.

## Closing around an object

If the gripper is already positioned around an object, exit the old session with X. To skip homing and keep the current simulated pose, run

```bash
/usr/bin/python3 VLA_Learning/teleop.py --resume
```

Tap C to close incrementally. Watch the wrist view and stop closing when the fingers grip the object. Use R to lift vertically and O to release. If the object prevents further closure, the controller reference can differ from the measured angle. Opening is still allowed in that case.

When opening, closing, lifting from existing grasp contact or carrying in short translation steps, the keyboard controller accepts reported OctoMap contacts on finger, fingertip and inner knuckle links near the tool centre. The region extends 50 mm horizontally and 50 mm above and below the centre, excluding the table and bin boundaries. This geometric check cannot distinguish nearby objects or confirm a successful grasp. A measured knuckle angle above 0.02 rad and a closing command 0.01–0.15 rad ahead of it suggest that the fingers are meeting resistance. Only then does the carry exception apply to translations of at most 20 mm, including lowering. Check the wrist view because tracking lag can also cause this difference. Arm, gripper base and self collisions still block the step. Homing and rotation retain their normal checks. No global MoveIt collision settings change.

### Placing a held object

Move above an open part of the bin, then lower with F one step at a time. Watch both cameras for clearance. Tap O until the fingers release, then raise with R. If the fingers resist closure, stop pressing C. An OctoMap rejection involving the gripper base is outside the finger exception. Check the scene and approach from a clearer position.

### Toggle OctoMap checks during Isaac teleoperation

Every keyboard session starts at `Ready | OctoMap OFF`. Tap **T** to enable OctoMap checks for manual steps. Tap **T** again to disable them. T sends no motion and never clears the shared map.

With checks off, manual steps can pass through obstacles represented only by depth voxels, including the table or bin. Watch both cameras and move one step at a time. The simulator still models physical collisions. The controller still rejects reported self-collisions, named obstacles, mixed contacts and unexplained path failures. Tracking checks, joint step limits and startup homing are unchanged.

### Refreshing a stale collision map

If repeated `<octomap>` rejections appear after moving an object, inspect both cameras. When the arm is stationary and the path looks clear, press **M** once. This clears the shared MoveIt OctoMap, so use it only in a dedicated Isaac session. The script waits for a newer filtered depth frame and a nonempty map. Objects hidden from the camera may still be missing.

Wait for `Map refreshed` and `Ready`, then retry one key. M sends no movement and never repeats a rejected command. If a collision persists, check the obstacle and change the approach.

## Touching the green bin in Isaac Sim

After homing, the keyboard session allows Robotiq gripper contact with the green bin. Isaac still simulates contact and logs `TELEOP BIN CONTACT` in `/tmp/scene.log`. Contact alone no longer pauses the cameras. MoveIt still checks the path and can reject a step into the wall.

Move clear of the bin before exiting. Closing the keyboard session restores the normal wall guard, even if the terminal closes unexpectedly. The camera-only command and startup homing do not enable the exception. Arm contact can still stop playback. Run other pipelines only after exiting teleoperation.

## If every key stops working

Check `tail -n 15 /tmp/scene.log`. A `WALL GUARD STOP` pauses Isaac and freezes joint feedback. The log identifies the contact. Exit teleoperation and restart the scene and motion stack together to clear pending controller goals. This resets the arm and objects. Restart teleoperation after the guard is active and joint feedback resumes.

If only `/isaac_joint_commands` is missing, check the motion window. An IK rejection applies to the requested pose and does not indicate a simulator stop.
