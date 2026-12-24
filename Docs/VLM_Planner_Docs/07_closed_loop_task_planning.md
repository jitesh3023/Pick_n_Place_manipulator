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
    I -.-> J{"Human checks the scene. Is the task complete?"}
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

