# Why does pick and place work when “go right” fails?

In the classical approach I tested both Grounding DINO and Florence-2 with the same prompt

> pick the red cube and place it on the green pad

This worked with both the models. Now if I give a much simpler prompt like `go right`, the robot doesn’t move.

My first thought was, since I am using a 4090 on RunPod now, can I use a bigger VLM for this?

## What am I actually passing to the model?

If I go back to [Module 6](../classical_docs/Module6:Perception.md), I was giving the model a query like `red cube`. In Module 7 I started typing the complete sentence. So where does that sentence get split up?

```text
"pick the red cube and place it on the green pad"
    -> task_cli.py sends the instruction to /pick_place
    -> pick_place.py extracts "red cube" and "green pad"
    -> /detect_object is called twice
         1) "red cube"
         2) "green pad"
    -> MoveIt Task Constructor plans the pick and place
```

By the time the model gets the query, I have already decided what the robot is going to do.

With `go right`, I stop at [task_cli.py](../../cloud/task_cli.py) itself. The CLI doesn’t recognise `go`. Even if I pass it directly to [pick_place.py](../../classical/src/ur5e_robotiq_pick_place/scripts/pick_place.py), what do I pick and where do I place it?

So just changing the model in the vision window won’t solve this.

## What I want to try

I want to pass the complete prompt along with the camera image to the VLM and see if it can decide which action to call. I already have pick and place. The first thing I need to add is a way to move the gripper relative to its current position.

For example, suppose I am looking at the camera feed in Foxglove and I type

> move the gripper 10 cm to the right

Here I mean right as I see it on the screen. Depending on how the camera is mounted, adding 10 cm to the world X coordinate could move the gripper in a completely different direction.

```text
"move the gripper 10 cm to the right" (camera view)
    -> VLM selects move_relative
    -> check the direction, distance and reference frame
    -> use TF to transform the 0.10 m displacement from the camera frame to world
    -> add it to the current gripper position
    -> plan with MoveIt and check the trajectory
```

If I just say `go right` and I haven’t set a default distance or reference frame, I want it to ask me how far and whose right.

## What I will test first

I want to try Qwen3-VL-8B-Instruct with Isaac Sim running on the same 4090.

For the first test I will only plan the motion. I want to check three things before I run anything in Isaac Sim.

1. `go right` -> Does it ask for the missing details?
2. `move the gripper 10 cm to the camera’s right` -> Does the planned gripper position end up 10 cm to the right in the camera frame?
3. `pick the red cube and place it on the green pad` -> Can it use the same pick and place code I tested in Module 7?

For each prompt I will note down the action the VLM picked, the values it passed and whether MoveIt found a valid plan. If the action isn’t supported or the target is out of reach, the robot should stay where it is.
