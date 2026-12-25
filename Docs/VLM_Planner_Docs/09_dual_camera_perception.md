# 09 — Dual-camera perception

The overhead camera selects the object and supplies the initial grasp. The wrist camera can refine that grasp at close range. An object can be outside the wrist view when the command starts.

## Step 1 — Add a wrist view

[The scene launcher](../../cloud/run_scene.py) uses [wrist_camera.py](../../cloud/wrist_camera.py) to mount a second RGB-D camera under `tool0` in Isaac Sim. It runs in the same scene window and has its own render product and ROS topics.

| Camera | Optical frame | Topic prefix | Role |
| --- | --- | --- | --- |
| Overhead | `scene_camera_optical` | `/camera` | Find objects and destinations across the workspace |
| Wrist | `wrist_camera_optical` | `/wrist_camera` | Measure the selected object near the fingers |

Both cameras publish `rgb`, `depth`, `depth_pcl` and `camera_info`. Isaac Sim and ROS share the [mount configuration](../../classical/src/ur5e_robotiq_bringup/config/wrist_camera.json). The camera stays fixed relative to the tool as the arm moves.

## Step 2 — Express both views in world coordinates

[camera_pairs.py](../../VLM_Planner/camera_pairs.py) pairs depth clouds captured within 20 ms of each other. It transforms each cloud into `world` using the camera pose at its own capture time. It discards pairs with missing transforms.

## Step 3a — Estimate a correction in preview

[wrist_refinement.py](../../VLM_Planner/wrist_refinement.py) compares the visible top surface inside the selected object's bounds across both views. It requires at least three stable pairs spanning 0.1 seconds and rejects partial or conflicting surfaces.

Preview displays half the horizontal difference between the estimated centers as a proposed correction. It leaves the planned grasp unchanged.

## Step 3b — Refine the GraspGenX approach during execution

[The pick-and-place task](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) uses the same approach for individual GraspGenX transfers and each transfer in a multi-object goal. The MTC-only grasp generator keeps its existing behavior.

```mermaid
flowchart TD
    A[Select target from overhead view] --> B{Complete GraspGenX and MTC plan?}
    B -- No --> C[Stop this transfer before motion]
    B -- Yes --> D{Can the final approach be isolated?}
    D -- No --> E[Execute original plan]
    D -- Yes --> F[Move to pre-grasp and pause]
    F --> G{Arm and gripper in expected state?}
    G -- No --> H[Stop]
    G -- Yes --> I{Reliable wrist correction?}
    I -- No --> J[Keep original remaining trajectory]
    I -- Yes --> K{Complete MTC replan from pause?}
    K -- No --> J
    K -- Yes --> L[Select refined remaining trajectory]
    J --> M[Check paused state again]
    L --> M
    M --> N{State still matches?}
    N -- Yes --> O[Execute selected trajectory once]
    N -- No --> H
```

At the pause, the planner uses the saved overhead target bounds so the arm can obscure the overhead view. It waits up to eight seconds for at least three stable wrist depth frames spanning 0.1 seconds. It excludes points behind the fingertip plane or within 2 mm of it.

The correction shifts the tool center point by half the measured XY offset, within a 0.5–3 mm range. Grasp height, orientation and gripper opening stay unchanged.

If the object is outside the wrist view, the surface is obscured or replanning fails, the arm can continue along the original approach. A motion failure stops execution without replaying the other trajectory.
