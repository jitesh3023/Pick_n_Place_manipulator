# 08 — Adaptive gripper opening and clutter-aware grasping

## Why does retrieval fail in the bin?

In one red object run, all 100 proposals across three attempts failed collision screening. The overhead gap estimate alone cannot tell whether the open fingers fit. The new diagnostics showed contacts between both fingertips and bin walls, and between a finger link and the right wall.

## Step 1 — Check the walls

[The validator](../../VLM_Planner/grasp_validation.py) models the four 10 mm walls separately in the isolated screening scene. It checks the approach in 5 mm increments. Look for `Found a contact` in `/tmp/pick-grasps.log` to identify the pair. Rejection summaries report the remaining approach distance. MTC checks the complete task with the rim, floor and neighboring depth cells grouped under `green_bin`. Its rejection log is in `/tmp/pick-task.log`.

## Step 2 — Match the opening to the grasp

For each pose, [the geometry code](../../VLM_Planner/grasp_geometry.py) examines a 20 mm strip through the proposed fingertip center, projects the samples along the closing axis and doubles the farthest absolute projection. It adds 5 mm on each side, rounds up to 5 mm and rejects requests above 85 mm. This is a visible span estimate. Hidden surfaces may extend farther.

The validator uses the nominal 85 mm open gap and changes in fingertip separation from MoveIt forward kinematics. It samples the active knuckle from 0 to 0.30 rad in 0.005 rad increments, including mimic joint motion. It chooses the most closed sample that leaves the requested gap. A narrow object can therefore receive more clearance than requested.

MTC uses one opening for a set of alternatives. In the bin we prefer the narrowest feasible opening, then rank poses with that opening. On the table we use the highest-ranked passing pose's opening. The grasp node publishes the joint target on `/grasp_preopening` and matching poses on `/grasp_selected_tcp`. [The task node](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) requires matching world frame and cloud stamp. A missing or invalid opening stops planning. Closing and release commands are unchanged.

## Step 3 — Try another visible object

```mermaid
flowchart TD
    A[Scan source] --> B[Choose a labeled candidate]
    B --> C[Estimate opening and screen each grasp]
    C -->|Screened poses| D[Plan full task with matching opening]
    C -->|Three empty selections| E[Exclude this ID for this scan]
    D -->|Explicit planning failure before motion| E
    E -->|Another eligible object| B
    E -->|None left| F[Report incomplete goal]
    D -->|Preview success| G[Show plan and stop]
    D -->|Approved execution| H[Execute and verify]
    H -->|Verified| A
    H -->|Uncertain| I[Use Step 07 verification rules]
```

[The goal loop](../../VLM_Planner/goal_loop.py) retains blocked objects as obstacles. It does not repeat a motion after a service or execution error. Scan-local exclusions expire after a transfer and fresh observation. Conflicting labels remain ineligible. The user still approves the whole goal once.

## Step 4 — Guarded fingertip contact in Isaac Sim

[The default launcher](../../cloud/run_scene.py) installs [a PhysX contact monitor](../../cloud/wall_guard.py) on robot rigid bodies in the unsaved session layer. It listens for contact with the green bin throughout simulation and uses this scene's interior planes.

```mermaid
flowchart TD
    A[Robot touches bin] --> B{Fingertip on interior wall face?}
    B -->|No| S[Latch stop and pause Isaac]
    B -->|Yes| C{Within force, penetration and time limits?}
    C -->|Yes| D[Continue monitoring each physics step]
    C -->|No| S
    S --> E[Request action cancellation and inspect scene log]
```

The experimental simulation limits are **2 N**, **0.5 mm penetration** and **100 ms**. The monitor sums contact impulse magnitudes across the fingertips over one physics step and divides by the timestep to estimate force. The timer resets after 50 ms clear. Rim, exterior, floor and non-fingertip contacts trigger a stop. A callback error also triggers a stop. Physics can advance until the end of the current app update. These thresholds are for simulation only. The guard does not regulate force.

Isaac writes a local heartbeat to `/tmp/ur5e-isaac-wall-guard` while physics advances. With a fresh heartbeat, [the wrist recovery heuristic](../../VLM_Planner/adaptive_grasp.py) may consider a finger strip flush with an interior face. A negative margin still fails. Without a heartbeat at request start the original 2 mm heuristic applies. MoveIt checks the full walls in either case. This tolerates incidental touch during execution. It does not plan pushes or permit overlapping trajectories.

The task checks the same simulator process before and during guarded execution. Loss of the heartbeat for two seconds, a process change or a stop during an action requests cancellation. Cancellation is asynchronous. If a stop occurs, inspect `grep 'WALL GUARD' /tmp/scene.log`, close the planner, and restart the simulation and controllers from a known state. The pause is latched. Do not resume a suspended trajectory.

### Validation

An isolated PhysX fingertip proxy moving into a static wall triggered the guard at 2.98 N estimated force. Tests cover brief and sustained contact, summed force, penetration, forbidden links and faces, guard loss and cancellation. The default scene passed a motion-free restart with both RGB-D streams and world transforms. Actual arm contact in the full scene remains untested.

## Live preview results

With five objects in the bin, a 70 mm request (0.160 rad) produced a complete orange sphere transfer plan. Red and blue passed early screening but failed MTC checks against the combined bin obstacle. Yellow failed a knuckle collision with the target. Purple had no screened pose in the five-object check. These were separate dry runs. No physical grasp, wall contact or full automatic emptying sequence was executed.

Restart the planner with `bash VLM_Planner/plan.sh`, select GraspGenX and enter `empty the bin onto the table` in preview mode. Preview stops at the first complete plan.

### Follow-up — recover candidates hidden by duplicate labels

The yellow and orange queries returned the same two boxes. The first box passed the 20% yellow cutoff with 21% coverage, while the second had 65%. The detector now compares all viable boxes for requested color coverage and uses detector rank to break ties. The minimum sample count, segmentation and depth checks still apply. Replaying the inventory queries on the live scene separated the orange and yellow objects and produced five eligible targets. This verifies target selection only.

### Follow-up — screen the tabletop target box before MTC

On the last table pickup the blue cube passed early screening with a requested 55 mm opening. MTC rejected both poses because the right fingertip intersected the target box. Changing the drop site could not resolve that pickup collision.

The detector now pairs each published cloud with its oriented collision box on `/object_detector/grasp_box`. Tabletop screening requires an exact frame and timestamp match. The box is added only to the validator's private scene. If the adaptive opening collides, the existing full-opening fallback rechecks the entire approach with the box and OctoMap present. Bin retrieval retains its separate geometry checks. Reload vision and grasps together when updating this interface.

Two live blue cube previews selected 85 mm and planned complete paths to (0.510, 0.335, 0.165) m with four objects in the bin. Physical pickup and release still require execution and verification.
