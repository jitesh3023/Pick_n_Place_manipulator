# How I tested “go right” in Isaac Sim

Before trying Qwen I wanted to check one thing. If I already know that I want to move the gripper 10 cm to the right, can I get MoveIt to plan that from wherever the gripper is now?

I used a small [Python script](../../VLM_Planner/preview.py) for this. It only recognises a few fixed prompts. I kept the parsing separate so I can test the same motion later with the output from the VLM.

## How I ran it

I left the four windows from the [RunPod setup](../../README.md) running and opened another SSH terminal. I ran these commands while the arm was idle.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
source /opt/ros/jazzy/setup.bash
source classical/install/setup.bash
python3 VLM_Planner/preview.py "go right"
```

I got `How far? Relative to which frame?` The script exits here so I have to give the full prompt again.

```bash
python3 VLM_Planner/preview.py "move the gripper 10 cm to the camera's right"
```

I used the X axis of `scene_camera_optical` for right and rotated the displacement into the world frame. I added that to the current position of `grasp_tcp` and kept the gripper orientation the same.

| Position in metres | X | Y | Z |
| --- | ---: | ---: | ---: |
| Start | 0.49255 | 0.13365 | 0.33490 |
| Target | 0.59255 | 0.13365 | 0.33490 |

With this camera setup only X changed. I got 16 points from `/compute_cartesian_path` with collision checking on. I passed the last set of joint angles to `/compute_fk` to see where the gripper would end up. The position error rounded to 0.000 mm. This is the planned position. I didn't move the arm.

I can also try left, up and down in camera view. Up means towards the top of the image. I limited each preview to 1 mm through 20 cm and set a 2 mm tolerance for the final position.

## What happened with the red cube?

```bash
python3 VLM_Planner/preview.py "pick the red cube and place it on the green pad"
```

This reached the existing `/pick_place` service with `plan_only=True`. The detector couldn't find a valid red cube. When I checked the RGB image the gripper was over the green pad and I couldn't see the cube either. I still need to repeat this with the cube visible.

To check the parser and camera directions without running Isaac Sim I use

```bash
python3 -B -m unittest discover -s VLM_Planner
```
