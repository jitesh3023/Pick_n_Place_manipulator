# Trying Qwen3-VL on the 4090

In the last test I had to type the command in a particular way. This time I wanted to see what would happen if I wrote “Could you shift the gripper ten centimetres toward the right edge of the camera image?”

I used Qwen3-VL-8B-Instruct with 4-bit NF4 quantization. I kept the same MoveIt code from [my first test](02_relative_motion.md). That way I can check what Qwen understood before looking at the trajectory.

## How I run it

I start the four windows from the [RunPod checklist](../../README.md) first. Then I open a separate SSH terminal and run

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
bash VLM_Planner/plan.sh
```

I wait for `preview>` and type one prompt at a time. I use `exit` to unload the model. Each line starts a new request. I only load Qwen and read a fresh image from `/camera/rgb` when the direct parser cannot handle the wording. If I get a clarification I originally had to type the whole instruction again. I changed this in [the conversation test](05_conversation.md).

When I use Qwen I can see its JSON in the terminal. The script accepts left, right, up and down in camera view from 1 to 200 mm, or the existing red cube to green pad task. For the pick I still use the detector running in the vision window. I only ask MoveIt for a plan.

## What I installed

I already have the weights under `/workspace/models/hf`. I only need this command if I set up another volume with the same pick environment and classical build.

```bash
bash VLM_Planner/setup.sh
```

I used the existing pick environment with PyTorch 2.11.0+cu128 and Transformers 5.27.1. I put Accelerate and bitsandbytes in `/workspace/envs/vlm-deps` so only the planner loads them. The original weights take about 17 GB on disk. I quantize them when I load the model.

The first offline launch failed because Transformers tried to load an extra activation kernel. I disabled optional Hub kernels in the model loader.

## What happened when I typed “go right”?

On the first run Qwen filled in 100 mm on its own. I had used 100 mm in the example in the system prompt. I changed the example and added a separate check against what I actually typed. I now check the direction, distance and camera reference before sending a move to MoveIt. I use digits with units for distances, although the check also understands zero through ten written out.

I repeated the test with Isaac Sim running. Peak PyTorch allocation for the planner was 6.53 GiB.

| What I typed | What I got |
| --- | --- |
| go right | A request for the distance and frame |
| Could you shift the gripper ten centimetres toward the right edge of the camera image? | 100 mm right, 16 trajectory points |
| slide left by 4 cm on screen | 40 mm left, 10 trajectory points |
| rotate the wrist | Unsupported |
| pick the red cube and place it on the green pad | Qwen selected pick. The detector couldn’t validate the cube so I didn’t get a pick plan. |

Both moves had a planned endpoint error of 0.000 mm at the displayed precision. I haven't tested execution. The two move requests show that the text was understood, but neither requires Qwen to reason about objects in the image.

## Why did it keep asking me for the camera frame?

I typed `go right 5 cm in camera view` and Qwen asked me for the distance and frame again. I even copied the example it suggested and got the same reply.

I now pass simple numeric moves straight to the preview code. I tested both `go right 5 cm in camera view` and `5 cm right in camera view`. Both gave me 12 points. With `go right 20 cm in camera view` I got 28 points. If I leave out the frame, the script asks me to specify it.
