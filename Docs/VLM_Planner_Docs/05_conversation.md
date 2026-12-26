# Can I just talk to the arm?

I typed `pick red cube and hold it` and the terminal asked me to specify the green pad. I hadn't said anything about the pad. Qwen had actually picked the right action, but the only pick function I had was the one from Module 7. It would pick, place, release and go home in one shot.

I split that task at the lift. Now I can ask for a hold without giving a destination.

## What I ran

I kept Isaac Sim, motion, vision and task running as in the [RunPod checklist](../../README.md). I restarted vision and task after changing the two Python nodes in the symlink build. If I start a fresh pod, the usual checklist loads the updated files.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
bash VLM_Planner/plan.sh
```

I tried these lines in the same terminal.

```text
preview> What do you see?
preview> where is the red cube?
preview> pick it up and hold it
preview> go right
How far? Relative to which frame?
preview> 5 cm in camera view
preview> open the gripper and then go home
```

Qwen described the red cube on the green pad. For the second question it called the detector, which returned (0.497, 0.198, 0.045) m in world coordinates. I didn't mention the cube in the third line. Qwen used the previous conversation and asked MoveIt to plan a hold for the red cube. I got a complete plan.

The first time I tried the follow-up about distance, Qwen guessed 50 mm before I gave it a number and then read 5 cm as 5 mm. I now keep the unfinished direction and check the distance in Python. On the repeat run I got a 50 mm plan with 24 points.

## Why did the grasp fail initially?

The cube was already on the pad. I measured the top at 70 mm above the floor. The old detector treated that as a 70 mm tall cube, so the fingers went too low. For this scene I know the cube is 50 mm tall and the pad is 20 mm thick. I corrected that particular box in the detector. This assumption won't work for arbitrary stacks.

The next failure was at attachment. MoveIt reported contact between the cube and the pad it was sitting on. I allowed that pair to touch during attachment and lift, then restored the check. I also tried the original pick and place prompt again and got a complete plan.

## What I can do in this session

I can ask Qwen to describe the image, get the gripper state, locate an object, move in camera view, open or close the empty gripper, hold an object, place it on a named support or go home. The conversation keeps the last ten turns. I type `forget` to clear the conversation without resetting Isaac Sim. Simple directions still have a shortcut so I don't need to load Qwen to move 5 cm.

I start in `preview`. Separate previews use the current pose each time. For a hold followed immediately by a place, I preview the original combined task, which includes a return home. In execution the standalone place ends after retreat. I ask for home separately.

I type `execute` to enable motion. I check each proposed action and type `y` to run it. This also applies to the simple moves from the earlier notes. I can decline to stop the sequence. The planner checks the simulator state again after motion. A failed complete-plan search gets one retry in preview. Execution errors stop the sequence.

I haven't executed the new hold and place sequence. I still have the [vertical drift](04_execution.md) to investigate. An attached object in MoveIt only tells me what the planner believes. I check the camera and finger position before continuing. If a grasp looks wrong I stop and inspect Isaac and the planning scene before issuing another command.

## Why did I get a dry run in execute mode?

I asked “can you pick up the red cube from the green pad please?” and got the coordinates of the cube. Qwen called only `detect`. That tool always runs a read-only lookup, even in execute mode.

I clarified that “from the green pad” tells me where the cube is. For a clear single pickup request I also check whether Qwen returned only a detection for the same object. In that case I use `hold`, which already includes detection.

I replayed the original detection response and got a complete hold preview. I then repeated the conversation with Qwen in execute mode. I got the confirmation for `hold` and answered `n` so the arm stayed in place.

## What happened when I said “place it on the floor”?

I executed the hold. MoveIt reported red_cube attached and the knuckle reading was 0.4703 rad. Qwen understood the next instruction, but MoveIt rejected the plan because the robot base was in collision with the floor.

I checked the detection log. The detector had added a box 0.641 m high for the floor. I removed just that box from the planning scene and kept the green pad and attached cube.

For floor placement I now use the original cube area from the README. The task node parameters are `floor_x` (0.50 m), `floor_y` (−0.20 m) and `support_z` (0 m). This is a fixed point. I check that the area is clear in Foxglove before confirming. For the 50 mm cube the target centre is 30 mm above the floor including 5 mm clearance. I got a complete placement preview without releasing the cube.

## Why did the same floor placement fail after a successful preview?

I tried executing the floor placement and got another planning failure. This time the target was correct. The log showed two valid release poses but the planner timed out twice at `move to place`. Each attempt had only one second. The 90 seconds in the terminal was the budget for the entire task.

For standalone placement I now plan a straight descent to the release pose. MoveIt connects the current pose to a point above the target. I set `place_connect_timeout` to five seconds and allowed up to six inverse kinematics solutions. I kept collision checking on.

I ran six consecutive previews with the cube still attached in MoveIt. All six returned complete plans. I haven't tested the actual release yet. Execution plans again so it can still produce a different result.

## Why did 40 cm fail?

I typed `move the arm to the left by 40 cm in camera view`. The parser missed the wording and I had limited each move to 20 cm. I now use one 400 mm limit for both the direct parser and the Qwen tool.

From the pose after placement I got a 48-point preview. World X went from 0.49966 m to a planned 0.09966 m. I declined execution during the test, so I haven't measured the actual tracking error for that distance.

## What happened after the 40 cm move?

I measured 399.912 mm to the left with a total tracking error of 0.352 mm on this run. When I asked for pick and place I got `Extra data: line 2 column 1`. The JSON reader found more text after the first value. I didn't have the raw output from that run.

I now accept a single array or separate JSON calls on successive lines. I validate the whole response before dispatching any tool. I repeated the prompt in preview and got detection, hold and place in order. MoveIt returned a complete plan. I haven't executed that new plan.

## Why did both 30 cm and 20 cm stop at 0%?

I shortened the move and still got 0%. Both attempts started from the same pose. I checked /check_state_validity and found that the gripper base and two knuckle links were already in collision with red_cube in MoveIt.

The gripper was covering part of the cube. A few depth pixels near the fingers made the cube look 297 mm tall. That box stayed in the scene even after the grasp failed.

I replaced only that box with a temporary 100 × 120 × 50 mm box around the last floor placement. I used a larger footprint because part of the cube was hidden. The next good detection replaces it. I now use the median depth of the red points and check the visible face against the known 50 mm cube before updating the scene. If I can't see enough of it, I keep the existing scene and move the gripper clear before trying another pick.

I repeated the failed pickup preview, then planned 30 cm left and 20 cm left from the same pose. I got 33 and 23 trajectory points respectively. I didn't execute either move. I still stop the remaining steps of a failed sequence because a place command assumes the pickup worked.
