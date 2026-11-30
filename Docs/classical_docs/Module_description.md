This is the order I followed while working on the classical approach->


| Step | Phase / Task | Completion Criteria |
| :--- | :--- | :--- |
| 1 | Robot description: UR5e + 2F-85 + grasp point | The full robot shows correctly in RViz |
| 2 | `ros2_control` on mock hardware | Arm and gripper controllers are active |
| 3 | MoveIt config (SRDF, IK solver, planners) | Plan + Execute works in RViz on mock hardware |
| 4 | Isaac Sim bring-up | The same controllers drive the simulated arm |
| 5 | Cameras + Octomap | The arm plans around an obstacle it hasn't been told about |
| 6 | Perception (text to 3D object) | "red cube" shows up as an object MoveIt avoids |
| 7 | MTC pick and place | The arm picks and places from a text instruction |
| 8 | Hardening + evaluation | A results table from repeated trials |
