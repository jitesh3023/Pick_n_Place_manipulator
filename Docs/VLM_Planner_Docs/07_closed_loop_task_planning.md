# 07 — From single-object commands to closed-loop task planning

## Current flow — Open-loop task planning with human verification

```mermaid
flowchart TD
    A["Human chooses one object and destination"] --> B["Planner interprets the command"]
    B --> C["Detect and locate the object using RGB and depth"]
    C --> D["Generate grasps with MTC or GraspGenX"]
    D --> E["MTC plans a collision-free motion"]
    E --> F["Human confirms simulated motion"]
    F --> G["Isaac Sim executes the motion"]
    G --> H["Planner reports robot state and camera observations"]
    H --> I["Planner waits for another command"]
    I --> J{"Human checks the scene. Is the task complete?"}
    J -.->|No| A
    J -->|Yes| K["Done"]
```

## Proposed flow — Closed-loop task planning

```mermaid
flowchart TD
    A["Human gives one goal, e.g. empty the table into the green bin"] --> B["VLM identifies source, destination and exclusions"]
    B --> C["Planner validates the goal"]
    C --> D["Observe fresh RGB, depth and gripper state"]
    D --> E["Update object locations using Grounding DINO, SAM and depth"]
    E --> F{"Can the planner verify the scene and any previous transfer?"}
    F -->|Unclear| S["Pause and report what needs checking"]
    F -->|Object slipped or missed destination| R{"Safe to retry within the retry limit?"}
    R -->|No| S
    R -->|Yes| D
    F -->|Yes| G{"Are all eligible objects accounted for at the destination?"}
    G -->|Yes| H["Report task complete"]
    G -->|No| I["VLM proposes the next object using the updated inventory"]
    I --> J["Planner checks the object and finds a clear drop location"]
    J --> K["Generate grasps with MTC or GraspGenX"]
    K --> L{"Can MTC plan a collision-free transfer?"}
    L -->|No| R
    L -->|Yes| M{"Execution confirmed?"}
    M -->|Preview only or declined| N["Show plan and stop without moving"]
    M -->|Yes| O["Execute one transfer in Isaac Sim"]
    O -->|Motion finished| D
    O -->|Execution status unknown| S
```

## Step 1 — GOAL INTERPRETATION:- Interpret the goal from the normal prompt

**Implemented and tested.** This covers the first three boxes in the proposed flow. The planner can identify a transfer goal and validate its direction. It stops before observing the scene.

### How to try it

Start a fresh planner session from the project root so it loads the latest code.

```bash
bash VLM_Planner/plan.sh
```

Choose either grasp generator. Goal interpretation happens before grasp planning, so the choice does not affect this step.

```text
preview> empty the table into the bin
Goal preview only. No motion requested.
```

```json
{
  "task": "transfer_all",
  "source": "table",
  "destination": "green bin"
}
```

### How the planner decides

In [planner.py](../../VLM_Planner/planner.py), `GOAL_RULES` tells Qwen3-VL-8B what the available locations mean. For this scene, “empty” means move everything to the other location. That is why “empty the bin” implies the table as the destination.

`preview_goal()` calls Qwen with the instruction alone, without a camera image. Python checks the returned JSON before choosing a path.

| Qwen response | Planner behavior |
| --- | --- |
| `single` | Pass the original request to the existing planner. This includes single-object transfers, questions and arm commands. |
| `transfer_all` | Accept only table → green bin or green bin → table. Print the goal and return to preview, even if the request came from `execute>`. |
| `clarify` or invalid output | Stop and ask for a clearer request. Subsets and exclusions are outside Step 1. |

## Step 2 — Scan Inventory:- Where are the objects?

**Read-only inventory.** Step 1 tells me what I want to move. Step 2 checks where the five known objects are before any decision about what to pick.

I restarted the vision service after changing the detector, then opened a fresh session with `bash VLM_Planner/plan.sh`. I tried both directions in the same session.

```text
preview> empty the table into the bin
```

After printing the goal, the planner showed

```text
Scanning the five scene objects...
table (5): red cube, blue cube, yellow cylinder, orange sphere, pink cuboid
green bin (0): —
unknown (0): —
```

I then tried `empty the bin`. The goal reversed and the inventory stayed the same. Both scans observed the same scene without moving anything.

### How the scan works

1. [planner.py](../../VLM_Planner/planner.py) passes a validated transfer goal to the inventory preview. Single commands still follow their existing path.
2. [inventory.py](../../VLM_Planner/inventory.py) checks for an open, empty gripper and a live depth frame. It sends one dry-run detection request per known object. The detector calls the pink cuboid `purple block`.
3. [object_detector.py](../../classical/src/ur5e_robotiq_perception/scripts/object_detector.py) recognizes the internal `inventory:` prefix. It fits each object using the tabletop or the 10 mm raised bin floor. It returns the pose and size before publishing a grasp cloud or updating MoveIt.
4. Python checks the detection timestamp, identity and world frame. It uses the rotated footprint to classify each object. A missed detection, a footprint across the rim or an implausible pose goes into `unknown`.


## Step 2A — Let the camera suggest the inventory

I removed the list of five names from [inventory.py](../../VLM_Planner/inventory.py). The bin dimensions and table bounds still describe this Isaac scene. Object names now come from the current RGB view.

### Hybrid discovery plan

```mermaid
flowchart TD
    A["Observe the workspace with the RGB-D camera"] --> B["2A · RGB image"]
    B --> C["Qwen proposes descriptions of visible movable objects"]
    C --> D["Grounding DINO and SAM locate each description"]
    D --> E["Project masked depth into world coordinates"]
    A --> G["2B · Depth in world coordinates"]
    G --> H["Filter supports, walls and likely robot geometry"]
    H --> I["Cluster the remaining points into possible objects"]
    E --> J["2C · Match detector boxes to clusters by footprint and height"]
    I --> J
    J --> K["Keep matched objects and flag uncertain matches"]
    J --> L["Keep unmatched clusters as unnamed objects"]
    K --> M["Combined inventory"]
    L --> M
    M --> N["Step 3 · Suggest one object in preview"]
```

Solid arrows show the current read-only path. The depth used in 2A checks a proposed label. Step 2B looks independently for surface clusters, including ones Qwen may have missed.

## Step 2B — What can depth find on its own?

I ran `bash VLM_Planner/plan.sh` and entered `empty the table into the bin` in preview. [planner.py](../../VLM_Planner/planner.py) now prints the depth results before asking Qwen for labels.

```text
Independent depth candidates (5)
  D1 table  xy=(0.299, -0.323)  top=0.045 m
  D2 table  xy=(0.309, 0.290)  top=0.050 m
  D3 table  xy=(0.499, -0.198)  top=0.050 m
  D4 table  xy=(0.637, -0.298)  top=0.061 m
  D5 table  xy=(0.673, 0.077)  top=0.079 m
```

In the same run six Qwen descriptions were located on the table. Two mentioned yellow. The detector could also leave a description unresolved, as it did for “black rectangular block”. The numbers count different things. Each D number identifies a visible cluster for this scan only. Each label is a description that may refer to the same object as another label.

### How the scan works

1. [depth_inventory.py](../../VLM_Planner/depth_inventory.py) reads the raw `/camera/depth_pcl` cloud. It uses the fixed Isaac camera pose to convert points into world metres. It uses no RGB labels.
2. Keep points more than 10 mm above the table or bin floor and exclude the bin walls with a 3 mm margin.
3. Group touching 5 mm cells in three dimensions. An earlier XY-only test merged a small part near the arm with the arm itself. Their different heights separated them in 3D.
4. Keep groups of at least 40 points, with horizontal spans of 12–160 mm and tops no higher than 150 mm in world coordinates. Print the midpoint of the visible XY bounds and the highest observed Z.

These thresholds suit the current small parts. They can miss thin or large objects, admit part of the robot or merge touching items. A hidden surface contributes no depth points. An empty scan cannot establish that the task is complete.

[The depth tests](../../VLM_Planner/test_depth_inventory.py) cover separate regions, the elevated arm, background, noise and empty input. All 58 planner tests passed. The live scan used a populated table and an empty bin. The occupied bin was tested with synthetic points.

## Step 2C — One row per depth cluster

When Qwen called the same item “yellow sphere” and “yellow circular object”, I wanted to know whether the two detections landed in the same place. I kept both descriptions so I could see the disagreement without counting the item twice.

[planner.py](../../VLM_Planner/planner.py) now prints a combined inventory. In [inventory.py](../../VLM_Planner/inventory.py), `scan()` keeps the detector's world pose and dimensions. `fuse()` compares them with the independent depth clusters.

1. Require the same location (table or green bin) and top heights within 15 mm.
2. Compare the axis-aligned XY bounds of the rotated detector box and the cluster. Their intersection must cover at least 30% of their union.
3. Assign the description only if exactly one cluster qualifies. Keep unmatched or ambiguous descriptions separate. Keep clusters without labels as `unnamed`.

### What I verified

I ran `empty the table into the bin` in preview. Qwen proposed six labels. Five matched depth clusters and “black square” remained unresolved.

I then replayed the seven descriptions from an earlier run through the live detector. Both yellow descriptions matched D5.

```text
Combined inventory (5 depth candidates, labels tentative)
  D1 table  purple rectangular block  xy=(0.299, -0.323)  top=0.045 m
  D2 table  blue rectangular block  xy=(0.309, 0.290)  top=0.050 m
  D3 table  red rectangular block  xy=(0.499, -0.198)  top=0.050 m
  D4 table  orange sphere  xy=(0.637, -0.298)  top=0.061 m
  D5 table  yellow sphere / yellow circular object  xy=(0.673, 0.077)  top=0.079 m
Unresolved descriptions: black rectangular block (unverified detection)
```
The scan assumes the scene stays still across sequential observations. Two touching objects can form one cluster, and matching a label to a location cannot verify the shape. IDs apply to one scan only.

## Step 3 — Which object should I try first?

I kept the same prompt and added one decision after the combined inventory. This step ends with a suggestion. It does not plan or execute a grasp.

```mermaid
flowchart TD
    A["Goal and combined inventory"] --> B["Keep matched clusters in the source"]
    B --> C{"Any candidates?"}
    C -->|No| D["Stop with completion unverified"]
    C -->|Yes| E["Measure gaps to nearby clusters and boundaries"]
    E --> F["Qwen proposes one ID"]
    F --> G{"Does the ID belong to this candidate list?"}
    G -->|No| H["Reject the response"]
    G -->|Yes| I["Show the object, destination and measured gap"]
```

### How the choice works

[planner.py](../../VLM_Planner/planner.py) passes the same cluster IDs and matched descriptions shown in the inventory to [selection.py](../../VLM_Planner/selection.py). Each cluster gets one entry even if it has several descriptions. Unnamed clusters still affect the gap calculation but cannot be selected yet.

I asked Qwen to prefer more space around an object and use a compact footprint to break ties. Python measures the shortest horizontal distance from each visible bounding box to another cluster, the table edge or a bin wall. The model returns only an ID. Python verifies that ID against the current source candidates and takes the destination from the original goal.

This gap is a ranking hint. It does not account for gripper orientation, arm reach or hidden obstacles. IDs expire with the scan.

## Step 4 — Preview or execute one transfer

I kept the same goal prompt. “Empty the table” now starts **one** transfer cycle. The planner returns to preview after the selected object, even if more remain. Step 5 adds a placement check before returning to preview.

```mermaid
flowchart TD
    A["Step 3 selection and depth bounds"] --> B["Resolve one detector query and show the route"]
    B --> C{"Mode?"}
    C -->|Preview| D["Request planning only"]
    C -->|Execute| E{"Confirm this one transfer?"}
    E -->|No| F["Return to preview"]
    E -->|Yes| G["Check empty gripper and request one transfer"]
    D --> H["Detect again and compare with the selected cluster"]
    G --> H
    H -->|Mismatch| F
    H -->|Match| I["Plan using the chosen grasp generator and MTC"]
    I -->|Preview or planning failure| F
    I -->|Confirmed execution and complete plan| J["Execute once and check release state"]
    J --> F
```

### How to try it

Start a fresh `bash VLM_Planner/plan.sh` session. Select 1 for MTC or 2 for GraspGenX. The updated task service must also be running. I restarted the task window once after editing the service.

```text
preview> empty the table into the bin
preview> execute
execute> empty the table into the bin
Plan and execute this one transfer in Isaac Sim? [y/N]
```

Enter or `n` cancels. Type `y` to authorize one complete pick and place. Review the object and destination each time. Execution scans again and plans a fresh path, so the selection can change since the previous preview. For the reverse direction, use `empty the bin`.

### How the selected object reaches MoveIt

[transfer.py](../../VLM_Planner/transfer.py) uses the selected cluster's descriptions and dimensions to resolve familiar aliases. For example, the scan's “purple rectangle” became “purple block”. A single unfamiliar description can go to the detector directly. Conflicting unresolved descriptions stop the request.

The existing PickPlace service receives an internal `inventory_transfer` request including the grasp generator, destination and cluster measurements. [pick_place.py](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) compares the detected box with the selection before planning. The XY center and top height must each agree within 15 mm, and each horizontal span within 20 mm. These tolerances can catch a moved object but cannot prove identity. An execution failure never triggers automatic resubmission.

## Step 5 — Did the selected object reach its destination?

The purple cuboid transfer ended with an open gripper and an empty attachment list. Those signals tell me the hand released. I still need to locate the cuboid.

```mermaid
flowchart TD
    A["One confirmed transfer finishes"] --> B{"Gripper open and attachment list empty?"}
    B -->|No| U["Stop and report uncertainty"]
    B -->|Yes| C["Detect the selected object again and scan raw depth"]
    C --> D{"Unique match at destination with consistent size and source clear?"}
    D -->|No| U
    D -->|Yes| E["Repeat the observation"]
    E --> F{"Distinct timestamps and stable position?"}
    F -->|No| U
    F -->|Yes| G["Report verified placement and stop"]
```

### What changed

[transfer.py](../../VLM_Planner/transfer.py) runs [verification.py](../../VLM_Planner/verification.py) after an executed Step 4 goal transfer. It uses the resolved object name and pre-transfer bounds because cluster IDs can change between scans. The existing RGB detector and depth fusion must agree on one cluster in the destination.

Each observation checks the height above the support and the footprint diagonal against the original object, allowing 15 mm and 30 mm differences respectively. A cluster within 25 mm of the original pickup center or a pre-existing destination cluster within 25 mm of the observed center makes the result uncertain. Two depth timestamps must be at least 0.2 simulated seconds apart. The center may move at most 8 mm horizontally and the top height at most 5 mm.

The fitted purple block box extended about 1.3 mm past the bin interior. Its visible depth surface ended inside the bin at a height of 55 mm, below the 95 mm rim. [inventory.py](../../VLM_Planner/inventory.py) now allows 3 mm of fitting error for below-rim boxes. A matching depth cluster inside the wall mask is still required.

### How I tested it

I used the original pickup bounds and the live scene after the user's transfer. I also checked a red cube that was still on the table against a green-bin destination.

```text
Placement verified: purple block at green bin, xy=(0.445, 0.428) m.
Object observed on table, expected green bin.
```

The live checks were read-only. [Verification tests](../../VLM_Planner/test_verification.py) cover both directions, stale or moving observations, occupied locations and dimension mismatches. All 79 planner tests passed.

To test the integrated path, restart `bash VLM_Planner/plan.sh`, select a generator, type `execute`, request `empty the table into the bin` and confirm one transfer. Preview and cancellation skip verification. The planner returns to preview after the check. Similar objects, occlusion or merged clusters can still make identity uncertain. Automatic repetition belongs to Step 6.

## Step 6 — Close the loop after verified placement

I can now give the goal once. The planner rescans and chooses again after each verified placement. **One confirmation covers the entire goal.** Step 6 replaces the single-transfer stopping point in Steps 4 and 5.

```mermaid
flowchart TD
    A["Interpret one goal"] --> B["Observe gripper, RGB and depth"]
    B --> C{"Fresh scan and expected source inventory?"}
    C -->|No| S["Stop and return to preview"]
    C -->|Yes| D{"Source candidates left?"}
    D -->|No| E["Check a second fresh depth frame and report visibility"]
    E --> S
    D -->|Yes| F["Select a matched source object"]
    F -->|None eligible| S
    F -->|Preview| G["Plan one transfer without moving"]
    G --> S
    F -->|First transfer| H{"Approve the entire goal?"}
    F -->|Already approved| I
    H -->|No| S
    H -->|Yes| I["Plan and execute one transfer"]
    I -->|Error| S
    I -->|Trajectory finished| J{"Release and placement verified?"}
    J -->|No| S
    J -->|Yes| B
```

### How I run it

I restart `bash VLM_Planner/plan.sh`, select MTC or GraspGenX, then enter

```text
preview> execute
execute> empty the table into the bin
```

I answer `y` once after reviewing the direction, generator and maximum transfer count. Enter or `n` cancels before any motion. The planner continues after each verified placement without asking again. Approval expires when the goal stops or finishes. For the other direction I use `empty the bin`. The verified count starts at zero for each new goal.

### How the planner checks progress

[goal_loop.py](../../VLM_Planner/goal_loop.py) keeps the original goal and generator. After a successful transfer it discards the selected scan ID. It expects each untouched source cluster to have a unique match within 25 mm of its previous center. Unexpected additions, missing objects or stale timestamps stop the loop. This bounds execution by the initial source count. Only verified placements count toward completion. There are no automatic motion retries.

The current scene exposed two perception issues. The fixed robot base produced a small depth cluster, so [depth_inventory.py](../../VLM_Planner/depth_inventory.py) excludes clusters wholly within 75 mm of the base origin. That region is a blind spot. When shadows confuse a description, the planner can try existing shape and colour aliases against the measured dimensions. A new detector response must still match depth before selection.

Before claiming the visible source is clear, the planner requires visible support surface and two fresh depth scans with no source clusters. This only covers detectable objects. Hidden, merged or unusually sized objects can escape detection. Unnamed source clusters prevent a clear result.

### Step 6 live run — Why did the final blue cube time out?

The loop verified the red cube and yellow cylinder, then selected the blue cube. The task service reported “No matching cloud response”. I reproduced the failure using a dry-run detection. The cube pose was correct, but seven of 317 points reached above the 160 mm grasp-cloud limit. The highest was about 600 mm above the table.

[The detector](../../classical/src/ur5e_robotiq_perception/scripts/object_detector.py) now clips red and blue cube points to the fitted, oriented cube with a 3 mm tolerance before publishing. [The grasp node](../../VLM_Planner/grasp_preview.py) also returns an empty pose array with the request header on a rejected cloud. The task service can distinguish that rejection from a missing response and use its existing bounded detection retries.

After restarting vision and grasps, I measured 310 points on the blue cube and seven screened grasps. The GraspGenX preview planned a drop at (0.500, 0.345, 0.165) m with four items already in the bin. I did not execute the transfer. [The rejection test](../../VLM_Planner/tests/test_grasp_timeout.py) checks the matching header and empty result.

### Step 6 live run — Retrieving the orange sphere near a corner

With all five objects inside the green bin, the first three GraspGenX batches rejected all 144 screened candidates. The former sphere-specific refinement expected the 61 mm ball center at 30.5 mm above world zero. Inside the bin the 10 mm floor raises that center to 40.5 mm. Using the correct support restored the centered grasps.

MTC then rejected the vertical approaches because the open gripper hit a wall. For this GraspGenX retrieval, [pick_place.py](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) starts the approach at a 0.19 rad knuckle angle and models the ball as a sphere. At that stage it kept the screened candidates and added tilted alternatives around the relevant bin diagonal. The alternatives preserve the seed TCP position and keep the jaws level. MTC checks them against the bin and nearby contents.

Two sphere-to-table previews produced complete plans. The final run screened 10 valid candidates. I restarted only the grasps and task services. No physical retrieval was attempted, so grip retention during the angled lift still needs testing.

## Step 7 — Recover when an object disappears after release

The orange sphere left the bin, but I could not find it on the table. Rolling off the edge is one possibility. The camera did not establish where it went.

### Gentler sphere placement

For the simulated orange sphere going from the bin to the table, [pick_place.py](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py) now targets 2 mm of clearance instead of 5 mm. The final 40–60 mm uses a vertical Cartesian descent with velocity and acceleration scaling reduced from 0.20 to 0.08. The gripper stays open and stationary for another 0.6 seconds before retreating. This does not change the other objects or bin drops.

### When the loop continues

```mermaid
flowchart TD
    A["Trajectory succeeded and release confirmed"] --> B["Observe placement"]
    B -->|Verified| C["Continue the original goal"]
    B -->|Missing detection| D["Repeat observation once without motion"]
    D -->|Verified| C
    D -->|Still missing| E["Record missing object and rescan both areas"]
    E --> F{"Open empty gripper, fresh scans and all other clusters accounted for?"}
    F -->|Yes| G["Continue with remaining objects under the original approval"]
    F -->|No| S["Stop and report uncertainty"]
    B -->|Stable at original pickup site| H["Skip this object for the rest of the goal"]
    D -->|Stable at original pickup site| H
    H --> F
    B -->|Ambiguous, unstable or unexpected location| S
    D -->|Other failure| S
```

[verification.py](../../VLM_Planner/verification.py) distinguishes a missing detection from a conflicting observation. [transfer.py](../../VLM_Planner/transfer.py) only retries the observation. [goal_loop.py](../../VLM_Planner/goal_loop.py) checks that the selected cluster left the source and the other source and destination clusters still match within 25 mm on fresh scans. A missing item never counts as verified. The final report lists it as incomplete even if the source is visibly clear. A timeout, uncertain release, planning failure or unexpected cluster still stops the run. No motion is retried.

### Step 7 follow-up — choosing a table spot after an unverified release

The camera saw clear tabletop at (0.50, −0.20) m while MoveIt still tracked the orange sphere there. MTC rejected all 16 red cube placement poses. For bin retrieval, both grasp generators now skip table patches overlapping tracked world-frame boxes or spheres, then check fresh depth at the remaining sites. The planner keeps the collision objects and all MTC checks. If no site passes, it stops before motion. A missing sphere remains unverified.

### Step 7 follow-up — missed tabletop cube pickup

A completed trajectory can leave the object at its source. The loop previously stopped when the cube stayed on the table. It now skips a missed pick when two fresh, stable RGB and depth observations match the original dimensions and source position within 25 mm. Two further scans must account for both areas, including the skipped object. It remains an obstacle and appears in the incomplete report. A new goal makes it eligible again. A subsequent blue cube preview showed fingertip targets 27–38 mm above the table, above the 25 mm cube center. The original contact was not recorded.

The initial cube-only fix used a 15 mm fingertip target. The shared method below supersedes both that fix and the earlier sphere-only grasp refinement.

### Step 8 — Geometry-based GraspGenX refinement

```mermaid
flowchart TD
    A[Segmented world XYZ cloud] --> B[GraspGenX proposals]
    B --> C[Project visible points along each proposed jaw direction]
    C --> D[Find local span and height above the support]
    D --> E{Enough visible material and jaw clearance?}
    E -->|No| F[Reject proposal]
    E -->|Yes| G[Center and level fingertips]
    G --> H[Include alternative approach angles inside the bin]
    H --> I[Rank and check IK and collisions]
    I --> J[MTC plans with screened poses only]
```

[grasp_geometry.py](../../VLM_Planner/grasp_geometry.py) receives points and poses without object labels. The table and bin floor are known planes at 0 and 10 mm in this scene. In a 20 mm strip near each proposed grasp, the planner estimates the visible span along the jaw direction and checks for depth samples across six sections. It rejects spans over 79 mm to leave 3 mm per side within the 85 mm opening. It uses the 98th percentile of local heights to reduce sensitivity to isolated high points.

The fingertip height is the support height plus the larger of 18 mm and half the measured height minus 10 mm. The 18 mm clearance and 10 mm pad offset are shared gripper settings. A grasp must still reach at least 5 mm below the visible top. These estimates assume the object rests directly on the support. A top view cannot establish hidden side contacts, stacked geometry, or grip stability.

[grasp_preview.py](../../VLM_Planner/grasp_preview.py) screens the refined poses and bin approach variants before passing them to MTC. The task node no longer appends sphere-specific poses afterward. Detector checks, MTC-only grasps, gripper commands and placement rules are separate and may still use object labels.

[Tests](../../VLM_Planner/test_grasp_geometry.py) cover varied heights and supports, tilted approaches, curved surfaces, gaps, excessive spans and invalid proposals. In a live dry run, five blue cube poses passed at 18 mm. The four objects in the bin produced 110 collision rejections and no accepted poses. These checks used the current planning scene without a reset. No pickup or full trajectory was tested.

### Step 8 follow-up — task service disappeared during a transfer

The task process exited with ROS InvalidHandle after the OctoMap refresh. Its executor was adding an event handler to the wait set during subscription teardown. The task now keeps both depth subscriptions alive for the node lifetime and waits for a newer camera stamp on every request. The CLI checks for loss of the service while waiting for a reply. It never resends a pending transfer. Losing a reply does not cancel any motion already underway. Inspect Isaac and /tmp/pick-task.log before starting a new goal.

### Recovery when MoveIt exits during an OctoMap read

The Jazzy 2.12.4 crash trace reached GetPlanningScene and getOctomapMsg during a live depth update. The [scene service](../../classical/src/ur5e_robotiq_moveit_config/src/locked_scene_service.cpp) holds MoveIt's LockedPlanningSceneRO while serializing the requested components, including the occupancy tree. The launch file disables the original service. For Isaac on Linux it also keeps the simple controller manager library loaded through process teardown to avoid the observed callback-group shutdown crash.

On a new checkout, build the plugin from the sourced ROS environment before launching motion.

```bash
cd classical
colcon build --symlink-install --packages-select ur5e_robotiq_moveit_config
source install/setup.bash
```

If the CLI reports MoveIt disappeared, inspect /tmp/pick-motion.log and /tmp/pick-task.log. Closing the CLI does not stop an already accepted trajectory. Check for live motion or held objects and stop the stalled task service before restoring MoveIt. If both controllers and robot state publisher are still running and move_group is absent, relaunch just MoveIt in a second motion pane using the sourced workspace.

```bash
ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac rviz:=false move_group_only:=true
```

Restart the task service and scan again. Restarting MoveIt loses its previous in-memory scene and attachments. This recovery does not resume a partially completed command. Stop both motion panes before a future full stack restart.

### Near-wall placement verification

A rotated detector box below the rim can overlap the wall even when depth
places the object inside. For fits exceeding the usual 3 mm margin by up to
3 mm, inventory fusion requires exactly one matching bin cluster, at least
70% XY intersection over union, centre agreement within 6 mm, top heights
within 5 mm and depth bounds inside the walls. The two-frame placement
check and motion collision geometry are unchanged.
