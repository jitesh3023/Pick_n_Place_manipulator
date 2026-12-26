# VLA Learning — π0.5 inference workflow

```mermaid
flowchart TD
    A["Language instruction"] --> P["π0.5 policy in LeRobot"]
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
