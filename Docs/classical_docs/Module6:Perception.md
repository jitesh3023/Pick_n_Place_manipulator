Module 6: Perception (text → 3D object)
Goal: type a text query like "red cube". A vision-language model finds it in the Isaac camera image, the depth image turns it into a 3D box, and the box is added to MoveIt's planning scene as a named collision object.

Done when: `ros2 service call /detect_object ... "{query: 'red cube'}"` adds `red_cube` to the planning scene (a box in RViz on top of the cube), and MoveIt treats it as an obstacle.

```text
ros2 service call /detect_object  "{query: 'red cube'}"
   └─ Florence-2 VLM on /camera/rgb ─> 2D box in the image
        └─ colour check ("red" → HSV mask inside the box)
             └─ /camera/depth + /camera/camera_info ─> 3D points (camera frame)
                  └─ TF scene_camera_optical ─> world ─> fitted box (centre, yaw, size)
                       └─ CollisionObject "red_cube" ─> /apply_planning_scene ─> MoveIt
```

Why a collision object if the Octomap already sees the cube? The Octomap is anonymous voxels: MoveIt avoids them but doesn't know "this is the red cube". A named object has an id, a pose and a size. Module 7 (MTC pick and place) needs exactly that to plan a grasp and attach the object to the gripper.

| File | Purpose |
| :--- | :--- |
| `ur5e_robotiq_perception/srv/DetectObject.srv` | Service: `query`, `dry_run` → `success`, `message`, `object_id`, `pose`, `size`, `bbox` |
| `ur5e_robotiq_perception/scripts/object_detector.py` | The node: Florence-2 + colour check + depth → box → planning scene |
| `ur5e_robotiq_perception/config/perception.yaml` | Model, topics, surface height, thresholds |
| `ur5e_robotiq_perception/launch/perception.launch.py` | Starts the node with the venv's Python |
| `classical/.venv/` | Python venv with CPU torch + transformers (git-ignored) |

Model choice: Florence-2 (Microsoft, 0.23B), a small vision-language model with built-in open-vocabulary detection. Measured on this laptop with Isaac running (CPU load ~14/16):

| Setting | Time per query |
| :--- | :--- |
| Florence-2-base, CPU, 8 threads, greedy | ~5 s |
| same, 4 threads | ~6–8 s |
| same, beam search (3 beams) | ~5–6 s |

It runs on the CPU on purpose: Isaac already uses ~2 of the 4 GB of GPU memory. 5 s is fine because you call it once before a pick, not every frame. `Florence-2-large` (0.77B) is one line in `perception.yaml` if detections are unreliable (slower).

Important behaviour: Florence-2 always returns a box, even when the object isn't there. With only the grey Module 5 cube in the scene, "red cube" still boxed the grey cube. So the node checks colour words itself: if the query has a colour (red, green, blue, yellow, orange, purple, pink, cyan, white, black, grey), at least 20% of the box must be that colour, otherwise it answers "no red object found". The colour mask also picks out the object's own pixels, so a bit of arm inside the box doesn't inflate the 3D size.

Limitation of the top-down camera: only the top face is visible, so the box is extended down to the floor (`support_z: 0.0`). Correct for objects resting on the floor; a floating object (like the Module 5 test cube) becomes a pillar down to the floor.

1) Python environment (once)
python3-venv isn't installed and needs sudo, so the venv is made with uv (already in ~/.local/bin). `--system-site-packages` keeps rclpy and cv_bridge visible; numpy stays < 2 because cv_bridge is built against numpy 1.x.
cd /mnt/moveit/classical
~/.local/bin/uv venv --python /usr/bin/python3 --system-site-packages .venv
touch .venv/COLCON_IGNORE
VIRTUAL_ENV=$PWD/.venv ~/.local/bin/uv pip install "numpy<2" torch torchvision --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match
VIRTUAL_ENV=$PWD/.venv ~/.local/bin/uv pip install transformers einops timm pillow "numpy<2"
.venv/bin/python -c "import torch, transformers; print(torch.__version__, transformers.__version__)"
-> 2.15.0+cpu 5.26.0 (transformers ≥ 5 has Florence-2 built in, no trust_remote_code)
The model (~450 MB) downloads to ~/.cache/huggingface on first start.

2) Build
conda deactivate          # conda's python3 breaks the service code generation ("No module named 'em'")
source /opt/ros/jazzy/setup.bash
cd /mnt/moveit/classical
colcon build --symlink-install --packages-select ur5e_robotiq_perception
source install/setup.bash
ros2 interface show ur5e_robotiq_perception/srv/DetectObject

3) Add a red cube in Isaac (simulation stopped)
Create → Shape → Cube, rename it red_cube, under /World.
Property → Transform: Translate 0.5, -0.2, 0.05 · Scale 0.1, 0.1, 0.1 (a 10 cm cube resting on the floor, inside the camera view).
Make it red: Property → Geometry → Display Color → red. If it still renders grey, Create → Material → OmniPBR, set Albedo/Base Color to red, and drag the material onto the cube.
Optional for Module 7: right-click the cube → Add → Physics → Rigid Body with Colliders Preset, so it can be grasped.
Save the scene (Script Editor save_as_stage, same file as before; never over the robot asset).

4) Run (Isaac playing first, then MoveIt, then perception)
Terminal 1: Isaac → File → Open → ur5e_robotiq_isaac/ur5e_robotiq_scene.usd → Play
Terminal 2:
ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac
Terminal 3:
source /opt/ros/jazzy/setup.bash
source /mnt/moveit/classical/install/setup.bash
ros2 launch ur5e_robotiq_perception perception.launch.py
-> "Model loaded in ~3 s", then "Ready: /detect_object"

5) Query (terminal 4)
Only detect, don't touch the planning scene:
ros2 service call /detect_object ur5e_robotiq_perception/srv/DetectObject "{query: 'red cube', dry_run: true}"
Detect and add to MoveIt:
ros2 service call /detect_object ur5e_robotiq_perception/srv/DetectObject "{query: 'red cube'}"
-> success=True, message="'red cube' at (x, y, z) size (sx, sy, sz) m, added to planning scene as 'red_cube'"
   expected roughly (0.50, -0.20, 0.05) and 0.10 × 0.10 × 0.10 m for the cube from step 3
A query for something that isn't there:
ros2 service call /detect_object ur5e_robotiq_perception/srv/DetectObject "{query: 'blue cube', dry_run: true}"
-> success=False, "no blue object found ..."
Calling it again with the same query replaces the object (e.g. after moving the cube in Isaac).

6) Check in RViz
- MotionPlanning → Scene Objects: `red_cube` is listed, and a box is drawn on the cube.
- To see what the model looked at: Add → By topic → /object_detector/debug_image → Image (green box = accepted, red box = rejected).
- Drag the arm's goal marker into the cube: the robot turns red (goal in collision) and Plan fails. A goal on the far side plans around it.
- Remove an object: Scene Objects tab → select it → Remove → Publish.

Verified on this machine (with the Module 5 grey cube, before the red cube was added):
| Query | Result |
| :--- | :--- |
| grey box | success, (0.251, 0.118) m, 0.196 × 0.178 m footprint (matches the pixel box back-projected by hand) |
| red cube | rejected: "Florence-2 box is 0% red" |
| robot arm | success (no colour word, so no colour check) |
| grey box (not dry run) | `grey_box` appeared in /get_planning_scene; removed again afterwards |

Troubleshooting
| Symptom | Cause / fix |
| :--- | :--- |
| colcon: `No module named 'em'` | conda's python3 is active: `conda deactivate`, delete `build/ur5e_robotiq_perception`, rebuild |
| `No module named 'torch'` at start | The node was started with system python; use the launch file (it runs `.venv/bin/python`) |
| "no RGB/depth/camera_info received yet" | Isaac not playing or the camera graph is missing |
| "/apply_planning_scene is not available" | move_group isn't running (terminal 2) |
| Box too big / includes the arm | Use a colour word in the query, or move the object away from the arm |
| Wrong object picked | Be more specific ("small red cube"), or set `model_id` to `florence-community/Florence-2-large` |


import omni.usd
stage = omni.usd.get_context().get_stage()
for prim in stage.Traverse():
    if not str(prim.GetPath()).startswith("/Graph"):
        continue
    for name in ("inputs:resetSimulationTimeOnStop", "inputs:resetOnStop", "inputs:useSystemTime"):
        attr = prim.GetAttribute(name)
        if attr and attr.IsValid():
            print("BEFORE", prim.GetPath(), name, attr.Get())
            if name == "inputs:resetSimulationTimeOnStop":
                attr.Set(False)
omni.usd.get_context().save_stage()
print("saved")