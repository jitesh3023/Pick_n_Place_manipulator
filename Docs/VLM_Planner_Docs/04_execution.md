# Did the gripper actually move?

I was getting 0.000 mm endpoint error in preview. That only told me where the last joint positions in the plan would put the gripper. I wanted to compare that with the joint positions coming back from Isaac.

I start the [same terminal](03_qwen.md) with `bash VLM_Planner/plan.sh`. I use `preview` to plan and `execute` to enable relative moves. I can switch back by typing `preview`. I leave the classical CLI idle while I do this.

```text
preview> go right 1 cm in camera view
preview> execute
execute> go right 1 cm in camera view
```

The second request plans again from the current pose and asks me to confirm before moving the simulated arm. For a move interpreted by Qwen I also confirm the direction and distance. Pick and place is still preview only.

I check the starting joints against /isaac_joint_states before sending the trajectory to /execute_trajectory. After MoveIt finishes I use /compute_fk with feedback from Isaac to calculate the position of grasp_tcp in world coordinates.

| Test | X change | Y change | Z change | Distance from target |
| --- | ---: | ---: | ---: | ---: |
| 10 mm right | 9.768 mm | 0.075 mm | -3.003 mm | 3.012 mm |
| 10 mm left | -9.475 mm | 0.076 mm | -2.887 mm | 2.935 mm |

I added a half second wait before reading the second result. The gripper still dropped. Going left brought it close to the original X but it ended up about 6 mm below where it started. I need to investigate this before chaining moves. If the measured error exceeds 2 mm the terminal now goes back to preview. That happens after the move and doesn't undo it.
