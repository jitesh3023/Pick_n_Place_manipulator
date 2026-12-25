# 09 — Dual-camera perception

## Step 1 — Add a wrist view

An arm approaching the bin can hide the target from the overhead camera. We keep that fixed view for the whole workspace and add a second RGB-D view that travels with the wrist. The first step publishes and displays both feeds. The existing planner, object detector, GraspGenX and OctoMap still consume only the overhead view.

```mermaid
flowchart TD
    A[Isaac Sim default scene] --> B[Overhead RGB-D]
    A --> C[Wrist RGB-D attached to tool0]
    B --> D[Existing planner and depth pipeline]
    B --> E[Foxglove]
    C --> E
    F[Robot joint states] --> G[World to tool0 transform]
    G --> H[Fixed tool0 to wrist optical transform]
    H --> E
```

### How the camera follows the gripper

[The camera setup](../../cloud/wrist_camera.py) creates a virtual camera under the USD tool0 prim. It copies the overhead publishing graph into a separate render product in the unsaved session layer. The original scene file stays unchanged. No camera housing, mass or collision shape is added.

The camera and ROS transform share [one mount configuration](../../classical/src/ur5e_robotiq_bringup/config/wrist_camera.json). In tool0 coordinates the optical center is 90 mm along Y and 30 mm along Z. A 30° optical roll aims it toward the space between the fingers. The USD camera uses a 180° axis conversion because it looks along negative Z. The ROS optical frame looks along positive Z.

### Start and inspect

On the next normal RunPod startup, the default `bash cloud/start_cloud.sh` adds the wrist camera. The existing `motion` window publishes the wrist transform in Isaac mode. There is no sixth tmux window. Opening the saved USD directly in the editor bypasses the runtime camera setup. A running simulator and motion launch need restarting to load this step. Restarting Isaac resets the scene.

Connect Foxglove to `ws://localhost:8765`. Add two Image panels, choose one RGB stream in each and set the 3D panel fixed and display frames to `world`. Enable one cloud at a time first.

| Signal | Overhead | Wrist |
|---|---|---|
| Color | `/camera/rgb` | `/wrist_camera/rgb` |
| Depth | `/camera/depth` | `/wrist_camera/depth` |
| Intrinsics | `/camera/camera_info` | `/wrist_camera/camera_info` |
| Cloud | `/camera/depth_pcl` | `/wrist_camera/depth_pcl` |
| Frame | `scene_camera_optical` | `wrist_camera_optical` |

Run the read-only stream check from the repository root once playback and motion services are ready.

```bash
source /opt/ros/jazzy/setup.bash
/usr/bin/python3 cloud/check_cameras.py
```

The check waits up to 25 seconds for advancing timestamps, populated messages, matching frame names and world transforms at depth timestamps. It does not check physical alignment. Inspect a shared table edge in the two clouds before using wrist measurements for grasp correction. A moving camera must use its transform at the image timestamp. The overhead camera's fixed world conversion is invalid for wrist points.

### Verification and next step

```bash
/workspace/envs/isaacsim/bin/python cloud/test_wrist_camera.py
```

The offline checks passed for graph isolation, the unchanged root layer, optical orientation and projected fingertip workspace. The live check passed after the scene reset. Both cameras published 640 × 480 RGB and depth images, camera info and point clouds with advancing timestamps. Both optical frames had world transforms at the sampled depth timestamps. One sample contained 307,200 positive finite depth values overhead and 211,939 at the wrist, matching the corresponding point cloud counts. Both fingertips and the gap between them were visible in the wrist image. The gripper occupies the upper part of that view.

On a cold start, wait for Isaac playback and an advancing /clock before starting the motion window. The controller spawner timed out during the initial load. Restarting motion after playback activated the joint state broadcaster and both trajectory controllers. No robot motion was commanded. Moving-camera alignment and frame rate have not been measured. The next step is comparing target positions from both cameras before enabling any feedback or pushing.

## Step 2 — Check alignment at rest and during a home move

[The alignment checker](../../cloud/check_alignment.py) reads both point clouds without sending commands. It subscribes with reliable delivery because best-effort delivery dropped many overhead clouds in the pod. It pairs frames at most 20 ms apart, uses each frame's own TF timestamp, and transforms both clouds into world coordinates. Missing reference patches are reported as unseen.

Run this from the repository root. The optional XY seed below is for the yellow cylinder in the reset scene when both cameras can see its top. Omit the option if the cylinder has moved.

```bash
source /opt/ros/jazzy/setup.bash
OPENBLAS_NUM_THREADS=1 /usr/bin/python3 cloud/check_alignment.py --target-xy .673 .077
```