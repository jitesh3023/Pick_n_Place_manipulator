# New RunPod checklist for the UR5e pick and place

Use this guide from start to finish each time you create a pod on the existing network volume. It assumes the project, setup scripts and Isaac Sim environment are already on that volume. You only need Foxglove Studio and SSH on the laptop. Local Isaac Sim and RViz can stay closed.

**One tmux session named `sim` keeps the pod running after SSH disconnects.** Each window runs a separate part of the project. For camera viewing alone, stop after step 4. For pick and place, use all five windows.

| Window | What it runs |
| --- | --- |
| isaac | Headless Isaac Sim, ROS camera and joint topics, Foxglove Bridge |
| motion | MoveIt, robot state publisher and arm and gripper controllers |
| vision | Grounding DINO Tiny or Florence-2 on CUDA and the /detect_object service |
| task | MoveIt Task Constructor and the /pick_place service |
| grasps | GraspGenX proposals for MoveIt Task Constructor |

## 1. Create the pod

- Attach the same network volume at `/workspace` in its datacenter.
- Use the Ubuntu 24.04 template with `NVIDIA_DRIVER_CAPABILITIES=all` and an RTX 4090 if available.
- Enable SSH over TCP. Copy the current public IP and mapped SSH port from **Connect**. Keep port 8765 private and use the tunnel below.

### Keep VS Code Remote SSH extensions and Codex chats across pods

**Before terminating the current pod**, close the remote VS Code window and run this in a separate SSH terminal as root. Repeat after each work session you want to keep. Wait for the saved message before terminating the pod.

```bash
bash /workspace/Projects/Pick_n_Place_manipulator/cloud/pod_editor.sh save
```

**On each new pod**, run this over regular SSH before the first VS Code or Codex connection. Skip it if you have never saved a snapshot. Restore stops if any destination already exists.

```bash
bash /workspace/Projects/Pick_n_Place_manipulator/cloud/pod_editor.sh restore
```

Connect with VS Code Remote SSH and choose **File → Open Workspace from File**. Open `/workspace/Projects/Pick_n_Place_manipulator/Pick_n_Place_manipulator.code-workspace` each time. Sign into Codex again if prompted. Chats from other working directories may appear under other projects.

The snapshot at `/workspace/.pod-editor/editor.tar` contains remote extensions, remote machine settings and Codex session files and index. Each save replaces the previous snapshot. Use one pod at a time and only a trusted private volume. Anyone with volume access may read prompts, code and settings or modify extension code. Codex login credentials, local databases and laptop extensions are excluded. The Codex sidebar may need to rebuild its history from the session files.

## 2. Install dependencies on the new container

Run the pod commands as root in a fresh Bash terminal **outside tmux**. Stay in this terminal for the remaining pod steps. The parentheses keep the system ROS environment out of Isaac Sim.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
bash /workspace/setup/install_ros.sh
(source /opt/ros/jazzy/setup.bash && ros2 pkg list | grep -x foxglove_bridge)
nvidia-smi --query-gpu=name,driver_version --format=csv
```

Look for `=== Isaac system libs ready ===` and `foxglove_bridge`. The first script also refreshes the apt package lists. Install the additional control and vision packages and build the five ROS packages.

```bash
apt-get install -y --no-install-recommends iproute2 python3-venv \
  ros-jazzy-{moveit,moveit-ros-perception,moveit-task-constructor-core,moveit-task-constructor-capabilities,ros2-control,ros2-controllers,ur-description,robotiq-description,cv-bridge,joint-state-topic-hardware-interface}
(source /opt/ros/jazzy/setup.bash && cd classical && colcon build --symlink-install)
```

Confirm all five packages finished. The RTX 4090 worked with driver `595.112.13`. If the GPU or driver changed, run this smoke test before starting the scene. Check that both STEP 1 and STEP 2 report OK.

```bash
(
  source /workspace/setup/env.sh
  source /workspace/envs/isaacsim/bin/activate
  python /workspace/setup/test_isaac.py 2>&1 | grep '==='
)
```

## 3. Start the simulation on the pod

Check `tmux ls` first. If `sim` already exists, use `tmux list-windows -t sim` and skip any windows already running. A fresh pod may report no tmux server.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
tmux new-session -d -s sim -n isaac -c "$PWD" 'bash cloud/start_cloud.sh'
tmux attach -t sim
```

Allow about 90 seconds for `PLAYING` and increasing `sim time` values. Press **Ctrl+B**, release, then **D** to detach. The simulation keeps running. If the window exits, inspect `/tmp/scene.log` and `/tmp/foxglove.log`.

## 4. Open the live camera on your laptop

Run this in a **laptop** terminal. Enter the current RunPod public IP and SSH port when prompted.

```bash
read -rp 'RunPod IP: ' POD_IP
read -rp 'RunPod SSH port: ' POD_PORT
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8765:127.0.0.1:8765 \
  -i ~/.ssh/id_ed25519 -p "$POD_PORT" "root@$POD_IP"
```

Leave the quiet terminal open. If SSH reports a changed host key, verify the new fingerprint using the pod's trusted web console first. Only after confirming the replacement, remove the stale entry with `ssh-keygen -R "[$POD_IP]:$POD_PORT"` and reconnect.

In Foxglove Studio, select **Open connection → Foxglove WebSocket**, enter `ws://localhost:8765` and open your saved layout. Start with an **Image** panel on `/camera/rgb`. The default tabletop scene includes red and blue cubes, a yellow cylinder, a purple block, an orange ball and an open green bin. Close depth and point cloud panels if the stream lags.

Foxglove displays ROS data from the pod. Opening it does not start motion.

## 5. Start the remaining four windows on the pod

Back in the original pod terminal, check the persistent vision environment. If this fails, see the recovery section below before continuing.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
(source /opt/ros/jazzy/setup.bash && /workspace/envs/pick/bin/python -c 'import cv_bridge, torch, transformers; print(torch.cuda.get_device_name(0))')
```

On a volume without GraspGenX weights and dependencies, run `bash VLM_Planner/setup.sh --grasps` once. After the GPU name appears, start the missing windows. This block skips any that already exist.

```bash
for mode in motion vision task grasps; do
  if ! tmux list-windows -t sim -F '#W' | grep -Fxq "$mode"; then
    tmux new-window -d -t sim: -n "$mode" -c "$PWD" \
      "bash cloud/start_task.sh $mode > /tmp/pick-$mode.log 2>&1"
  fi
done
tmux list-windows -t sim
```

Give the nodes time to start. The first model download can take several minutes. Repeat these checks until ready.

```bash
tail -n 5 /tmp/pick-{motion,vision,task,grasps}.log
(
  source /opt/ros/jazzy/setup.bash
  ros2 control list_controllers
  ros2 service list | grep -Ex '/detect_object|/pick_place'
)
```

Confirm that `arm_controller`, `gripper_controller` and `joint_state_broadcaster` are active, both services appear and the vision log shows the selected detector loading on CUDA. Wait for `Ready for /object_detector/object_cloud` in `/tmp/pick-grasps.log`. The four windows write their output to the logs above, so an empty window is normal.

To preview a full GraspGenX plan without moving the robot, run this from the project root. Keep the `graspgenx` prefix. Plain pick commands use the classical grasp generator.

```bash
bash VLM_Planner/plan.sh 'graspgenx pick the red cube and place it in the green bin'
```

## 6. Enter your prompt

Open a separate pod terminal outside tmux. Leave Foxglove on /camera/rgb.

```bash
cd /workspace/Projects/Pick_n_Place_manipulator
python3 cloud/task_cli.py
```

The launcher sources ROS automatically. At the `robot>` prompt, type one line at a time. A plain pick instruction **moves the simulated robot**. Prefix it with `plan` to preview without motion.

```text
plan pick the red cube and place it in the green bin
pick the red cube and place it in the green bin
```

Wait for the result before entering another instruction. Execution detects the objects and replans. To request a return to the original area, try `pick the red cube and put it at 0.5 -0.2`. Coordinates are world X and Y in metres on the ground plane. This requires a visible cube and a reachable target. The parser supports single pick-and-place requests, with a named destination or an X Y pair.

| Command | Effect |
| --- | --- |
| `status` | Check the simulation clock, ROS services, controllers and active detector |
| `models` | List supported vision models |
| `model dino` | Use Grounding DINO Tiny (pod default) |
| `model florence` | Use Florence-2 Base |
| `clear_map` | When idle with an empty gripper, confirm with `y` to restart the motion window and rebuild OctoMap from depth. Isaac and the detector stay running. |
| `reset` | After confirmation, restart the active project windows and reload the default scene. Allow several minutes. Reconnect Foxglove if needed. |
| `help` | Show examples |
| `exit` | Close the prompt and leave the simulator running |

Switch models only while idle. Confirm with `y`. Only the vision window restarts. The selection lasts for this tmux session, including scene resets. A fresh session defaults to Grounding DINO Tiny. The local launch keeps the YAML default. Both detectors pass their selected box to SAM 2.1 Small before depth projection. The first launch downloads the weights to the shared Hugging Face cache. For the previous colour-mask baseline set `use_sam: false` in `classical/src/ur5e_robotiq_perception/config/perception.yaml` and restart vision. The prompt grammar stays the same. The depth estimator still assumes a fixed support height, so verify stacked objects before attempting a grasp.

I use a Foxglove Image panel for `/object_detector/mask` or `/object_detector/debug_image` and a 3D panel with fixed frame `world` for `/object_detector/object_cloud`. I open the panels before asking “Where is the blue cube?” in the VLM planner. These topics update on successful requests, including dry runs. The mask is in image coordinates and the cloud contains depth points above the support surface in metres. A failed request can leave the previous result on screen.

If a download fails, inspect `/tmp/pick-vision.log`. To recover with the original detector, run `tmux set-environment -t sim PICK_VLM florence-community/Florence-2-base` and start the missing window using step 5.

Use `clear_map` if you suspect stale obstacles. It restarts MoveIt and the controllers, discarding temporary planning-scene objects. The next pick request detects its targets again. Wait for the map confirmation and try `plan` first. The prompt lock covers other updated CLI pick and plan requests only. Avoid concurrent ROS commands and resets.

Use reset only when the robot is idle. A reset discards the current simulation state. If the windows are missing or you need to recover manually, follow step 7. Closing the prompt does not cancel a submitted task.

## 7. Reconnect, reset or shut down

- **Reconnect to the same pod** with the tunnel in step 4. Inspect the existing windows with `tmux list-windows -t sim`. Detaching does not stop the pod or billing.
- **Reset for another run** from outside tmux using the block below. Wait for the simulator to exit, then repeat steps 3–6. Keep the tunnel open and reconnect Foxglove if needed.
- **Finish for the day** by stopping the windows below, closing the laptop tunnel with Ctrl+C and stopping or terminating the pod in RunPod. Preserve the network volume.

```bash
for window in task grasps vision motion isaac; do
  if tmux list-windows -t sim -F '#W' 2>/dev/null | grep -Fxq "$window"; then
    tmux send-keys -t "sim:$window" C-c
  fi
done
```

If you started Isaac manually in an interactive shell, type `exit` in that window after Isaac closes. The launcher reuses an existing Foxglove bridge on port 8765.

## Recovery only — missing vision environment

Skip this on normal pod starts. If `/workspace/envs/pick` is missing, create it once on the volume. Use system Python 3.12 for ROS Jazzy and NumPy 1.x for cv_bridge. Keep this separate from the Isaac environment.

```bash
(
  set -e
  source /workspace/setup/env.sh
  uv venv --python /usr/bin/python3 --system-site-packages /workspace/envs/pick
  source /workspace/envs/pick/bin/activate
  uv pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128
  uv pip install transformers==5.27.1 einops timm pillow 'numpy<2'
)
```

Return to step 5. If the environment already exists but the GPU check fails, inspect the error and `nvidia-smi` before changing the environment.
