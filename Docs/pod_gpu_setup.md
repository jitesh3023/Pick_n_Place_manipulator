## Step 1: Install ROS 2 Jazzy + Foxglove Bridge

In the pod terminal, paste the whole block:

```bash
mkdir -p /workspace/setup
cat > /workspace/setup/install_ros.sh <<'EOF'
#!/usr/bin/env bash
set -e
export DEBIAN_FRONTEND=noninteractive
apt update
apt install -y curl software-properties-common locales tmux
locale-gen en_US.UTF-8
add-apt-repository -y universe
V=\$(curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest | grep -F tag_name | awk -F'"' '{print \$4}')
curl -L -o /tmp/ros2-apt-source.deb "https://github.com/ros-infrastructure/ros-apt-source/releases/download/\({V}/ros2-apt-source_\){V}.noble_all.deb"
dpkg -i /tmp/ros2-apt-source.deb
apt update
apt install -y ros-jazzy-ros-base ros-jazzy-foxglove-bridge python3-colcon-common-extensions
echo "=== ROS 2 Jazzy ready ==="
EOF
time bash /workspace/setup/install_ros.sh
```

### Verification

Run the following command to verify the installation:

```bash
source /opt/ros/jazzy/setup.bash && ros2 pkg list | grep foxglove
```

**Expected output:** `foxglove_bridge`

### On Every New Pod Start

From now on, run the saved setup script whenever you start a new pod:

```bash
bash /workspace/setup/install_ros.sh
```


## Step 2: Pod → SSH Tunnel → Foxglove

### 2a. Pod: Start the Bridge and a Test Message

In your pod terminal, source ROS 2, launch the Foxglove bridge in the background, and publish a test message:

```bash
source /opt/ros/jazzy/setup.bash
ros2 launch foxglove_bridge foxglove_bridge_launch.xml port:=8765 > /tmp/foxglove.log 2>&1 &
ros2 topic pub /chatter std_msgs/msg/String "data: hello from runpod" -r 1
```

### 2b. Laptop: Create the SSH Tunnel

Open a new terminal on your laptop and run:

```bash
ssh -N -L 8765:localhost:8765 root@203.57.40.91 -p 10175 -i ~/.ssh/id_ed25519
```

> **Note:** This command produces no output while active. Leave this terminal window open to keep the tunnel running.

### 2c. Foxglove Studio: Connect and View Data

1. Select **Open connection** → **Foxglove WebSocket**.
2. Enter `ws://localhost:8765` and click **Open**.
3. Add a **Raw Messages** panel and select the `/chatter` topic (if a Raw Messages panel is already visible in the bottom-right corner, simply select `/chatter` from its topic dropdown).


## Step 3: Install Isaac Sim on `/workspace` (Once)

### 3a. Verify NVIDIA Driver Graphics (Vulkan) Support

Isaac Sim requires the graphics components of the NVIDIA driver (Vulkan), not just CUDA. Check that your container exposes them:

```bash
echo "caps: \$NVIDIA_DRIVER_CAPABILITIES"
ls /etc/vulkan/icd.d/ /usr/share/vulkan/icd.d/ 2>/dev/null
ldconfig -p | grep -E "libGLX_nvidia|libEGL_nvidia|libnvidia-encode" | head
```

### 3b. Pod: Add System Libraries Required by Isaac Sim

Append the required `apt` packages to your `install_ros.sh` script so they reinstall automatically on every pod start, then run the updated script:

```bash
cat >> /workspace/setup/install_ros.sh <<'EOF'
apt install -y libglu1-mesa libegl1 libgl1 libvulkan1 libxrandr2 libxinerama1 libxcursor1 libxi6 libsm6 libice6 libxt6
echo "=== Isaac system libs ready ==="
EOF
bash /workspace/setup/install_ros.sh
```

### 3c. Pod: Install `uv`, Python 3.12, and Isaac Sim (15–30 min)

Start a `tmux` session so the installation continues running even if your SSH or VS Code connection drops:

```bash
tmux new -s isaac
```

Inside the `tmux` session, create your environment settings file and install `uv` (one-time setup):

```bash
cat > /workspace/setup/env.sh <<'SCRIPT'
export PATH=/workspace/tools/uv:\$PATH
export UV_PYTHON_INSTALL_DIR=/workspace/tools/python
export UV_CACHE_DIR=/workspace/.cache/uv
export OMNI_KIT_ACCEPT_EULA=YES
export HF_HOME=/workspace/models/hf
SCRIPT
source /workspace/setup/env.sh

curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/workspace/tools/uv UV_NO_MODIFY_PATH=1 sh
```

*(Optional)* If an older Isaac Sim 5.1 virtual environment exists, remove it first:

```bash
deactivate 2>/dev/null
rm -rf /workspace/envs/isaacsim
```

Create the Python 3.12 virtual environment and install PyTorch and Isaac Sim 6.0.0.1:

```bash
uv venv --python 3.12 --seed /workspace/envs/isaacsim
source /workspace/envs/isaacsim/bin/activate
uv pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cu128
time uv pip install "isaacsim[all,extscache]==6.0.0.1" --extra-index-url https://pypi.nvidia.com --index-strategy unsafe-best-match
```

### 3d. Create the Isaac Sim Verification Script

Inside the `tmux` session, create a headless test script to verify the installation:

```bash
cat > /workspace/setup/test_isaac.py <<'SCRIPT'
from isaacsim import SimulationApp
app = SimulationApp({"headless": True})
print("=== STEP 1 OK: app started ===", flush=True)
for _ in range(60):
    app.update()
print("=== STEP 2 OK: 60 frames rendered ===", flush=True)
app.close()
SCRIPT
```

## Step 4: Run the Headless Isaac Sim Scene with ROS 2 Bridge

### 4a. Create the Scene Runner Script

Create the `cloud` directory and write `run_scene.py` to load your USD scene headless, enable the ROS 2 bridge, and start playback:

```bash
mkdir -p /workspace/Projects/Pick_n_Place_manipulator/cloud
cat > /workspace/Projects/Pick_n_Place_manipulator/cloud/run_scene.py <<'SCRIPT'
"""Load an Isaac Sim scene headless on the pod, enable the ROS 2 bridge and press Play."""
import argparse, time
from pathlib import Path
from isaacsim import SimulationApp

REPO = Path(__file__).resolve().parents[1]
DEFAULT_USD = REPO / "classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd"

ap = argparse.ArgumentParser()
ap.add_argument("--usd", default=str(DEFAULT_USD))
args, _ = ap.parse_known_args()

app = SimulationApp({"headless": True})

# The ROS 2 bridge must finish starting (app.update) before the stage is opened,
# otherwise Isaac Sim 6.0 segfaults in omni.graph.core while loading this scene.
from isaacsim.core.utils.extensions import enable_extension
enable_extension("isaacsim.ros2.bridge")
app.update()

import omni.usd, omni.timeline
from isaacsim.core.utils.stage import is_stage_loading

if not omni.usd.get_context().open_stage(args.usd):
    raise SystemExit(f"could not open {args.usd}")
app.update()
while is_stage_loading():
    app.update()
for _ in range(30):
    app.update()
print(f"=== SCENE LOADED: {args.usd} ===", flush=True)

timeline = omni.timeline.get_timeline_interface()
timeline.play()
print("=== PLAYING (Ctrl+C to stop) ===", flush=True)

last = time.time()
try:
    while app.is_running():
        app.update()
        if time.time() - last > 10:
            print(f"sim time {timeline.get_current_time():.1f} s", flush=True)
            last = time.time()
except KeyboardInterrupt:
    pass
timeline.stop()
app.close()
SCRIPT
```

### 4b. Configure the Environment and Launch the Scene

Activate your environment, link the internal Isaac Sim ROS 2 Jazzy libraries, and run the script while filtering key log output:

```bash
source /workspace/setup/env.sh
source /workspace/envs/isaacsim/bin/activate
export ROS_DISTRO=jazzy RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export LD_LIBRARY_PATH=\$LD_LIBRARY_PATH:(find VIRTUAL_ENV -type d -path "*ros2*/jazzy/lib" | head -1)
echo "ROS libs: \$LD_LIBRARY_PATH"

cd /workspace/Projects/Pick_n_Place_manipulator
python cloud/run_scene.py 2>&1 | tee /tmp/scene.log | grep -E "===|sim time|Error|ROS2|rclpy"
```


## Step 5: View the Cloud Simulation on the Laptop (Foxglove)

Your laptop's Isaac Sim (5.x) cannot attach to the pod's Isaac Sim (6.0) as a viewer. Instead, the pod runs the simulation headless, and you view its ROS 2 output in Foxglove through the SSH tunnel from Step 2.

### 5a. Pod: Start the Scene and the Bridge

Run this inside `tmux` so it keeps running if your connection drops. `cloud/start_cloud.sh` starts the Foxglove bridge on port 8765 (or reuses one that is already running), then runs `cloud/run_scene.py`:

```bash
tmux new -s sim            # or: tmux attach -t sim
cd /workspace/Projects/Pick_n_Place_manipulator
bash cloud/start_cloud.sh  # optional: --usd /path/to/other_scene.usd
```

Wait about 90 seconds for `=== PLAYING ===` and `sim time ...` lines to appear.

Optional check from a second pod terminal:

```bash
source /opt/ros/jazzy/setup.bash && export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic list                  # /camera/rgb, /camera/depth, /camera/depth_pcl, /camera/camera_info, /clock, /isaac_joint_states, /isaac_joint_commands
ros2 topic hz /isaac_joint_states  # ~90 Hz
```

### 5b. Laptop: Tunnel and Foxglove

1. Start the same SSH tunnel as in Step 2b. The IP address and port change every time the pod restarts.
2. In Foxglove, open `ws://localhost:8765`.
3. Add these panels:
   - **Image**: `/camera/rgb` (and `/camera/depth`)
   - **3D**: `/camera/depth_pcl` (set the fixed frame to the camera frame shown in the panel)
   - **Plot** or **Raw Messages**: `/isaac_joint_states`

> **Tip:** Camera images are the heaviest topics. If the stream lags, close the `/camera/depth_pcl` panel first.

Stop with `Ctrl+C` in the `sim` tmux window.

## Checklist for Each New Pod

### 1. When Creating the Pod in RunPod

* Attach the same network volume, mounted at `/workspace` (the pod must be in the volume's datacenter).
* Use the same template configuration (**Ubuntu 24.04**, `NVIDIA_DRIVER_CAPABILITIES=all`).

---

### 2. In the Pod's Terminal

#### Install System & ROS 2 Dependencies
```bash
bash /workspace/setup/install_ros.sh          # ~3–5 min; ends with "=== Isaac system libs ready ==="
source /opt/ros/jazzy/setup.bash && ros2 pkg list | grep foxglove     # Expected: foxglove_bridge
nvidia-smi --query-gpu=name,driver_version --format=csv
```

> **Driver Check:** Version `595.112.13` is known to work. If the GPU or driver version differs, run the quick verification test first:
> ```bash
> source /workspace/setup/env.sh && source /workspace/envs/isaacsim/bin/activate
> python /workspace/setup/test_isaac.py 2>&1 | grep "==="     # Expected: both STEP OK lines
> ```

#### Start the Simulation
```bash
tmux new -s sim
cd /workspace/Projects/Pick_n_Place_manipulator
bash cloud/start_cloud.sh
```
*Wait about 90 seconds until `=== PLAYING ===` appears.*

---

### 3. On Your Laptop

1. In RunPod, open the pod's **Connect** tab and copy the new IP address and port (these change with every pod).
2. Start the SSH tunnel in a terminal:
   ```bash
   ssh -N -L 8765:localhost:8765 root@<NEW_IP> -p <NEW_PORT> -i ~/.ssh/id_ed25519
   ```
   > **Note:** If SSH warns about `REMOTE HOST IDENTIFICATION HAS CHANGED`, clear the old host key with:
   > ```bash
   > ssh-keygen -R "[<NEW_IP>]:<NEW_PORT>"
   > ```
3. Open **Foxglove Studio**, connect to `ws://localhost:8765`, and select your saved layout.
