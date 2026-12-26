# 09 — Dual-camera perception

1. **Add a wrist camera.** Mount a second RGB-D camera on the wrist to complement the overhead view.
2. **Align the two views.** Pair depth frames by timestamp and transform both point clouds into world coordinates.
3. **Refine the grasp.** Use wrist depth to adjust the overhead grasp when the target is clearly visible. Otherwise, keep the original grasp.
4. **Adapt the grasp in tight spaces.** If initial planning fails, move to a collision-free observation pose and use local clearance to adjust grasp orientation and gripper opening.
5. **Reposition blocked objects.** Use a controlled gripper push to create clearance, then rescan before attempting a grasp.
6. **Integrate recovery into the closed loop.** After each scan, choose whether to grasp directly, inspect more closely, adapt the grasp, reposition an object or pick another accessible object first.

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
    B -- No --> C[Stop before motion, or Step 4 recovery for bin picks]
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

## Step 4 — Adapt the grasp in tight spaces

[The pick-and-place task](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) applies this recovery to GraspGenX picks from the green bin. A bin pick can fail before any motion in two ways: GraspGenX returns no valid pose after three detections, or MTC finds no complete plan for any candidate. In either case the task makes one observation attempt. It never repeats a pick after the arm has started it.

```mermaid
flowchart TD
    A[GraspGenX pick from green bin] --> B{Valid poses and complete plan?}
    B -- Yes --> C[Normal transfer with optional wrist refinement]
    B -- No --> D{Preview?}
    D -- Yes --> E[Report recovery available, no motion]
    D -- No --> F{Collision-free top-down view 10 or 14 cm above object?}
    F -- No --> X[Report blocked object]
    F -- Yes --> G[Move hand above object]
    G --> H[Capture stable wrist depth]
    H --> I[Return home to clear overhead view]
    I --> J{Wrist view valid and object unmoved?}
    J -- No --> X
    J -- Yes --> K[Rank jaw angles by local clearance]
    K --> L[Screen IK, collisions and opening]
    L --> M{Complete MTC plan?}
    M -- No --> X
    M -- Yes --> N[Execute adapted transfer once]
```

### Observation

`_observe` plans a single MTC `MoveTo` that places the fingertips over the saved overhead target, with the tool axis pointing straight down. The planning scene contains the bin walls, the remaining contents and the detected object. It tries 10 cm above the object first, then 14 cm.

At the observation pose, `capture_closeup` reads the wrist depth stream with the same checks as Step 3. It needs three stable frames, a visible top surface within 6 mm of the saved target, and no points on the gripper side of the fingertip plane. It returns the last wrist cloud in world coordinates. The arm then returns home, even if the wrist view is unusable, so the overhead camera has a clear view of the bin again.

### Adapted grasps

[adaptive_grasp.py](../../VLM_Planner/adaptive_grasp.py) combines the wrist cloud with a fresh overhead cloud:

1. Both views must locate the object top within 6 mm of the original selection.
2. Twelve vertical jaw angles in 15° steps start at the detected object yaw. `refine_grasps` centers each pair on the visible top face and sets grasp depth.
3. `required_opening` sets the opening from the top face, including 5 mm per pad.
4. Each finger body occupies a 14 mm × 24 mm strip outside the opening. The strip must:
   - stay 2 mm inside the walls or allow zero margin with the [Chapter 08 contact guard](08_adaptive_gripper_opening.md) active,
   - keep at least 16 mm from any point above fingertip height minus 12 mm,
   - show visible bin floor beside the pad on both sides.
5. The task ranks the remaining angles by their smallest margin to a wall or neighbor.

`screen` runs the ranked poses through the same isolated MoveIt validator used by GraspGenX. It checks the 60 mm approach for IK, joint jumps and collisions at the required opening. It keeps up to six poses with the narrowest feasible opening.

The task rebuilds the bin collision model from the fresh overhead cloud and refreshes the OctoMap. It then plans the transfer from home with the adapted poses and pre-opening. Execution follows the Step 3 path, including optional wrist refinement before the final approach. If no observation pose, valid view, adapted grasp or complete plan is available, the task reports the object as blocked.

### Pre-grasp feedback settling

The purple block transfer stopped at the wrist checkpoint after the controllers reported success. A later comparison against the saved approach showed a maximum joint error of 0.0041 rad. The original failing sample was not recorded. The task now polls MoveIt at 100 ms intervals with a two-second settling window and requires two consecutive readings within the original tolerances (0.015 rad for arm joints and 0.025 rad for the gripper). Missing or invalid joint data and unexpected attachments stop the task immediately. Persistent mismatches identify the joint and its measured and expected positions. Rechecking feedback never replays motion.

### Recovery after a moving wrist observation

The close-up reader discards a moving observation window and starts a new one within the original eight-second deadline. It still requires three distinct frames spanning at least 100 ms, with translation within 1 mm and rotation within 0.5 degrees. Persistent motion remains a rejection.

After an unsuccessful observation the task must finish returning home and confirm the hand is open and empty before reporting a recoverable block. The goal loop then checks a newer overhead scan against both areas before considering another eligible object. The failed object stays excluded until a transfer changes the scene. An observation motion failure, failed return, missing attachment feedback or changed scene stops the goal.

The private validator also clears its cached collision objects before importing each current snapshot. Alternating table and bin checks confirmed that the solid bin proxy was replaced by four individual walls on retrieval and restored for tabletop screening. A red cube preview passed initial screening but MTC still rejected a finger collision with the bin geometry. No live observation motion was run for this change.

### Wrist retry screening

After returning home, the task sends candidate poses, scores and face points to a
short-lived MoveIt screening process. On this pod the finger angle calculation
segfaulted with NumPy 2.5.4 and completed with 1.26.4. The task launcher sets
`PICK_SCREEN_PYTHON` to `/workspace/envs/pick/bin/python` for this check.
The worker only reads the scene and checks grasps. It returns candidate indices
and a shared opening angle. A crash, invalid response or 45 second timeout stops
the retry without sending a pick. Preview stops before the wrist motion.

## Step 5 — Reposition blocked objects

### 5a — Preview the displacement

Select GraspGenX and enter `empty the bin onto the table` at `preview>`.
The planner prints independent shifts for eligible objects before the normal
transfer preview. In execution it reports shifts only after exhausting candidates
and confirming the scene after a blocked wrist observation. Check the printed
world coordinates because IDs can change between scans.

[The estimator](../../VLM_Planner/reposition.py) tries 16 directions and
10, 15, 20 and 25 mm translations of each visible footprint. It rejects a
swept rectangle that reduces the initial minimum gap to walls or other visible
clusters, including unnamed ones. It skips gaps below 3 mm or already at
35 mm, requires at least 5 mm improvement and favors the shortest shift reaching
35 mm. These are preview heuristics. Depth bounds can miss hidden geometry.

| Live scan | Proposed world XY shift | Estimated minimum gap |
| --- | --- | --- |
| Purple block | 0, −25 mm | 6 → 29 mm |
| Yellow cylinder | −10.6, −10.6 mm | 24 → 35 mm |

These are independent estimates of object motion. Step 5a alone only proposes motion.
In particular, the 6 mm gap may leave too little room to insert a fingertip.

### 5b — Screen a local side-push path

The same GraspGenX bin preview now checks one open-jaw approach for each
suggested shift. [The path generator](../../VLM_Planner/push_preview.py)
aligns the jaw axis with the shift. It estimates contact at the back of
the visible bounding box, with the opposite finger beyond the object.

1. Check the projected object width plus 6 mm against the 85 mm opening.
2. Sample descent from 180 mm world height, a 3 mm approach, the proposed
   push, a 3 mm withdrawal and a vertical lift. Samples are at most 3 mm apart.
3. Check both estimated finger footprints against the walls and all visible
   bin neighbours. Keep 2 mm of extra wall clearance.
4. In a separate read-only process, check IK continuity, forward kinematics
   and MoveIt collisions at each sample. Stop at the first failure.

In the two-object scene the purple block exceeded the opening along the
suggested direction. On the diagonal yellow-cylinder approach the right
fingertip intersected the back wall during descent at TCP height 58 mm.
Neither path is ready for contact execution.

These are local Cartesian samples only. The preview does not connect the
current arm pose to the start, time the path, model object movement or
authorize contact. The static OctoMap can reject intended object contact.
Other approach directions and contact strategies remain untested.

### 5b follow-up — Sequential push strategies

Run `bash VLM_Planner/plan.sh`, select GraspGenX and enter `empty the bin onto the table`.
The planner calls the [strategy selector](../../VLM_Planner/push_strategies.py) automatically in preview and after exhausting eligible grasps with a confirmed blocked observation in execute mode.
For each object the selector keeps the best displacement per direction from
Step 5a, then tries these modes in order across the retained directions.

1. **open** straddles the object along the push direction.
2. **closed** turns the jaws across the push and uses the configured 0.7 rad
   closed position. The estimated remaining gap is 12 mm.
3. **single+** and **single-** align one open finger with the support edge or
   corner and check clearance for the idle finger on either side.

The first passing local path ends the search for that object. Geometry or
collision rejection advances to the next candidate. Worker failure stops
screening for that object. Each object is evaluated independently. No movement
is requested. A passing result still needs approach planning from the current
arm pose, contact monitoring and a fresh scan before further action.

On the two-object scene, none of 28 purple-block or 16 yellow-cylinder
candidates passed. The visible bounding box can overestimate corner extent
on rounded objects. A failed search only rules out the sampled paths.

### 5b follow-up — Top drag and tilted fingertip fallback

After both single-finger modes fail, the same selector continues in order.

5. **top-drag** uses the closed gripper, aligns the distal edges along the
   longer visible dimension and lowers them to the estimated top. The TCP
   stays 13.1 mm above that height based on the closed fingertip mesh. It
   translates horizontally, releases vertically and lifts.
6. **tilted** inclines the closed gripper 30 degrees toward the interior,
   placing the leading edge about 4 mm below the estimated upper edge on
   the rear side. It pushes horizontally, withdraws diagonally and lifts.

Both check distal pad clearance and sample the local path with the 0.7 rad
gripper state in MoveIt. The first passing mode stops the search per object.
Preview only screens local paths. Execution also requires the full guarded plan in Step 5c.

In the two-object test, top-drag passed 86 samples for the purple block
(world XY 0, −25 mm) and 61 for the yellow cylinder (−10.6, −10.6 mm).
Separate tilted checks on those same directions rejected both for wall
clearance. These outcomes depend on the current scan.

The contact estimates use visible bounding boxes. They do not establish
surface flatness, applied force, friction or actual displacement. The local preview does not command motion or apply preload.

### 5c — Guarded motion in the Isaac scene

Run `bash VLM_Planner/plan.sh`, select GraspGenX, enter `execute` and
then `empty the bin onto the table`. The single goal confirmation includes
repositioning. Ordinary transfers take priority. A candidate qualifies only
after wrist recovery reports the arm home and empty and a new scan accounts
for the scene. A service failure or uncertain motion stops the goal.

The [task server helper](../../VLM_Planner/push_task.py) reconstructs the
selected path from fresh overhead depth. It checks the bounds, displacement
and empty hand, then plans a complete MTC task including approach from the
current pose, finger configuration, descent, contact, withdrawal, opening and
return home. During contact only, the two fingertips may overlap OctoMap
voxels. Explicit bin geometry and depth cells for neighbours stay solid.
The top drag uses a 10 mm stroke and requires depth evidence of a flat
surface under both pads. An empirical height correction offsets simulated
joint tracking error. It is 4.24 mm at 612 mm radial reach and varies by
0.016 mm per mm of reach, clipped to 3–8 mm. This is specific to the Isaac
drives and has only been tested near the purple block. It is a position
command with contact monitoring, without continuous force regulation.

When the local preview finds a fingertip touching an OctoMap voxel during
the intended top contact, execution asks MTC to plan against the explicit
bin and neighbour geometry before selecting it. A wall collision never
qualifies for this additional check.

The [Isaac guard](../../cloud/wall_guard.py) acknowledges a unique request
and monitors PhysX contacts while the task server renews its lease. An
unexpected object contact, force over 7 N, penetration over 1 mm, accumulated
contact over 6 simulation seconds or a lost lease latches a stop. Wall limits
from Chapter 08 still apply. These limits are experimental and simulation-only.
A latched stop requires restarting Isaac. Never resume a paused trajectory.

### 5d — Verify and retry

[Push feedback](../../VLM_Planner/push_feedback.py) requires a confirmed
nonzero contact report and an open, empty gripper. It takes two new RGB
detector and depth observations. Each must identify one matching object
inside the bin. The planner requires at least 4 mm of forward progress,
at most 8 mm lateral drift and at least 3 mm more clearance. Neighbours
must still match within 6 mm and the target must settle within 4 mm across
the observations. A changed count, geometry mismatch or stale frame stops
the goal. The planner never counts a push as a transfer.

The goal loop uses the newly matched depth ID for a fresh GraspGenX
request. Only a verified placement advances the transfer count. Each
blocked label gets at most one push per goal.

```mermaid
flowchart TD
    A[No remaining direct grasp] --> B{Confirmed home and empty after wrist observation?}
    B -->|No| S[Stop and report]
    B -->|Yes| C[Screen displacements and six push modes]
    C --> D{Full plan and live guard?}
    D -->|No| S
    D -->|Yes| E[Guarded contact, retreat and return home]
    E --> F{Contact confirmed and two scans agree on improvement?}
    F -->|No| S
    F -->|Yes| G[Retry GraspGenX with new bounds]
    G --> H[Verify placement and rescan]
```

### Simulation check and limitations

The test used a temporary USD session layer with a purple block and yellow
cylinder in opposite bin corners. The saved scene and friction settings
were unchanged. Early top-drag attempts triggered the original 5 N guard and MoveIt
cancelled execution. After adjusting the height and shortening the stroke,
the 10 mm drag on the purple block completed with 4.03 N peak force and
1.783 s of measured contact. The block remained at the original depth
location. Verification stopped the goal before another grasp. A stationary
object can still produce substantial fingertip contact force.

Successful displacement, re-identification and a subsequent automatic pick
remain unverified together in Isaac. Tests with controlled observations
exercise the successful retry, reordered IDs, stale scans, displaced
neighbours and repeat-push prevention.

### Yellow cylinder force stop

With the original 5 N limit, the cylinder trial reached 5.47 N after 0.100 s of contact. Isaac latched
the stop and MoveIt preempted the trajectory. The local checks had passed,
but they do not predict contact force. On a matching push request the task
now reports the recorded force even after the heartbeat stops. This final
sample cannot authorize a new motion. Restart the simulator and ROS stack
after a latched stop. Restarting the planner alone leaves Isaac paused.
