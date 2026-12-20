# Why does pick and place work when “go right” fails?

In the classical approach I tested both Grounding DINO and Florence-2 with the same prompt

> pick the red cube and place it on the green pad

This worked with both the models. Now if I give a much simpler prompt like `go right`, the robot doesn’t move.

My first thought was, since I am using a 4090 on RunPod now, can I use a bigger VLM for this?

## Classical vs VLM_Planner

I was already using Grounding DINO and Florence-2 for perception. What changed when I added Qwen was how I decide which actions to call and in what order.

### 1. Classical

```text
                  User instruction
                         ↓
                    task_cli.py
                         ↓
                   /pick_place
                         ↓
                   pick_place.py
                         ↓
            Regex extracts object and target
                         ↓
                  /detect_object  ← RGB + depth + camera info
                         ↓
             Grounding DINO or Florence-2
                         ↓
             Depth projection into 3D
                         ↓
             MoveIt Task Constructor
             Sequence I wrote in Python
                         │
                 Open the gripper
                         ↓
                 Approach and grasp
                         ↓
                  Lift the object
                         ↓
                Move to destination
                         ↓
                Release and retreat
                         ↓
                    Return home
                         │
                         ▼
              MoveIt motion planning
                         ↓
                   ros2_control
                         ↓
                 UR5e in Isaac Sim
                         ↓
              Joint and camera feedback
```

I defined the sequence in `pick_place.py`. The detector gets queries like `red cube` and `green pad`. It doesn't decide which one to pick up.

### 2. VLM_Planner

```text
             User instruction + camera image
                            +
           Robot state + conversation history
                            ↓
                       planner.py
                            ↓
                     Qwen3-VL-8B
                            ↓
                High-level task planning
                            ↓
              Ordered tool calls in JSON
                            ↓
               conversation.py → invoke()
                            │
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
      Detect               Move             Manipulate
        │                   │                   │
  /detect_object        preview.py         /pick_place
        │                   │                   │
 DINO or Florence-2     MoveIt plans       pick_place.py
        │              a straight path          │
 Depth projection           │                  MTC
        │               motion.py               │
  3D object pose        executes it       MoveIt plans and
        │                   │             runs the stages
        ▼                   └─────────┬─────────┘
  Report location                     ↓
  to the user                   ros2_control
                                      ↓
                               UR5e in Isaac Sim
                                      ↓
                           Observation and feedback
                                      ↓
                          Context for the next turn
```

I can ask Qwen to choose several tools in one response. `planner.py` runs them in order. A standalone detection just reports where the object is. A manipulation skill can also call the detector internally when it needs a pose.

For a simple directional command, the direct parser in `planner.py` can select `move` without calling Qwen. In preview mode I stop after planning.

### What is the difference between move and manipulate?

When I say **“move the arm 5 cm left in camera view”**, I am telling the gripper where to go relative to its current position. I keep its orientation and opening unchanged. This is the `move` tool.

When I say **“pick up the red cube and hold it”**, I am telling the robot what I want to happen to the cube. The arm still has to move, but it also has to find a grasp, close the fingers at the right point and lift the cube. I use the `hold` tool for that.

```text
         Move                              Manipulate
  “Go 5 cm left”                       “Pick up the cube”
          ↓                                     ↓
  One Cartesian path                    Find the cube
          ↓                                     ↓
  Keep the same grip                    Open and approach
          ↓                                     ↓
  Stop 5 cm left                        Close, attach and lift
```

`Manipulate` is a label in the diagram. The actual tools are `hold`, `place` and `gripper`. I also route `home` through the same MTC service. If I already have the cube in the gripper and ask for a 5 cm shift, I still use `move` because I want to keep the same grasp.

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

## My original plan for relative moves

I want to pass the complete prompt along with the camera image to the VLM and see if it can decide which action to call. I already have pick and place. The first thing I need to add is a way to move the gripper relative to its current position.

For example, suppose I am looking at the camera feed in Foxglove and I type

> move the gripper 10 cm to the right

Here I mean right as I see it on the screen. Depending on how the camera is mounted, adding 10 cm to the world X coordinate could move the gripper in a completely different direction.

```text
"move the gripper 10 cm to the right" (camera view)
    -> the direct parser or Qwen selects the move tool
    -> check the direction, distance and reference frame
    -> use TF to transform the 0.10 m displacement from the camera frame to world
    -> add it to the current gripper position
    -> plan with MoveIt and check the trajectory
```

If I just say `go right` and I haven’t set a default distance or reference frame, I want it to ask me how far and whose right.

## My first test plan

I want to try Qwen3-VL-8B-Instruct with Isaac Sim running on the same 4090.

For the first test I will only plan the motion. I want to check three things before I run anything in Isaac Sim.

1. `go right` -> Does it ask for the missing details?
2. `move the gripper 10 cm to the camera’s right` -> Does the planned gripper position end up 10 cm to the right in the camera frame?
3. `pick the red cube and place it on the green pad` -> Can it use the same pick and place code I tested in Module 7?

For each prompt I will note down the action the VLM picked, the values it passed and whether MoveIt found a valid plan. If the action isn’t supported or the target is out of reach, the robot should stay where it is.
