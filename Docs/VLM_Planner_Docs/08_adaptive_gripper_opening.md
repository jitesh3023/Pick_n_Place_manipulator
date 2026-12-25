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

## Step 4 — Wall contact boundary

The planner keeps all walls solid. The available collision result cannot establish a light contact force. Allowing a fingertip and wall to overlap in the collision matrix would also permit penetration. Intentional contact remains deferred until there is monitored contact feedback and a controller that can stop on excessive force or penetration.

## Live preview results

With five objects in the bin, a 70 mm request (0.160 rad) produced a complete orange sphere transfer plan. Red and blue passed early screening but failed MTC checks against the combined bin obstacle. Yellow failed a knuckle collision with the target. Purple had no screened pose in the five-object check. These were separate dry runs. No physical grasp, wall contact or full automatic emptying sequence was executed.

Restart the planner with `bash VLM_Planner/plan.sh`, select GraspGenX and enter `empty the bin onto the table` in preview mode. Preview stops at the first complete plan.

### Follow-up — recover candidates hidden by duplicate labels

The yellow and orange queries returned the same two boxes. The first box passed the 20% yellow cutoff with 21% coverage, while the second had 65%. The detector now compares all viable boxes for requested color coverage and uses detector rank to break ties. The minimum sample count, segmentation and depth checks still apply. Replaying the inventory queries on the live scene separated the orange and yellow objects and produced five eligible targets. This verifies target selection only.
