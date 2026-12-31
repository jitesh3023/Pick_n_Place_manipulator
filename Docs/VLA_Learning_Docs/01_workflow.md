# VLA Learning — SmolVLA on the UR5e

## Implementation steps

1. **[Control the robot](02_control_the_robot.md).** Set up teleoperation in Isaac Sim, check motion limits and practice one pick and place.
2. **[Collect demonstrations](03_dataset_collection.md).** Record single-object transfers and full table clears in separate LeRobot datasets. Each demonstration includes the instruction, two camera views, joint positions and commands.
3. **Fine-tune SmolVLA with LoRA.** Use the five single-object datasets and the table-clearing dataset. Evaluate both tasks on unseen layouts.
4. **Test the robot.** Run the policy in Isaac Sim with safety checks. Compare its results with the classical and VLM pipelines on the same tasks.

## Inference workflow

```mermaid
flowchart TD
    A["Language instruction"] --> P["SmolVLA policy in LeRobot"]
    B["Overhead RGB"] --> O["Synchronize observations"]
    C["Wrist RGB"] --> O
    D["Six UR5e joint positions"] --> O
    E["Gripper position"] --> O
    O --> P
    P --> F["Action chunk<br/>Six joint targets and one gripper target per step"]
    F --> G{"Safety checks pass?<br/>Joint, velocity and contact limits"}
    G -->|Yes| H["Robot controller · ros2_control"]
    G -->|No| S["Stop and report"]
    H --> I["UR5e and Robotiq 2F-85 in Isaac Sim"]
    I -->|New images and joint feedback| O
```
