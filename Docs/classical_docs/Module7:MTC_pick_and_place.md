Module 7: MTC pick and place
Goal: one text instruction, e.g. "pick the red cube and place it on the green pad", makes the arm find both objects (Module 6), plan a full pick and place with MoveIt Task Constructor (MTC), and execute it.

Done when: in Isaac, `ros2 service call /pick_place ... "{instruction: 'pick the red cube and place it on the green pad'}"` picks the cube up and puts it on the pad.

```text
/pick_place "pick the red cube and place it on the green pad"
  └─ parse → object "red cube", target "green pad"  (or "put it at 0.5 0.3")
       └─ /detect_object ×2 (Module 6) → red_cube + green_pad in the planning scene
            └─ MTC task:
                 current state
                 allow hand + object vs <octomap>
                 open hand
                 connect ............ OMPL, arm moves above the cube
                 pick object: approach ↓ · grasp pose IK · allow hand↔cube · close hand · attach · lift ↑
                 connect ............ OMPL, carrying the cube
                 place object: place pose IK · open hand · forbid hand↔cube · detach · retreat ↑
                 return home
            └─ execute through move_group (/execute_task_solution) → arm_controller / gripper_controller
```

MTC plans every stage together before anything moves: if no grasp can lead to a valid place, nothing is executed.

| File | Purpose |
| :--- | :--- |
| `ur5e_robotiq_pick_place/srv/PickPlace.srv` | `instruction`, `plan_only` → `success`, `message` |
| `ur5e_robotiq_pick_place/scripts/pick_place.py` | Parses the text, calls `/detect_object`, builds and runs the MTC task |
| `ur5e_robotiq_pick_place/config/pick_place.yaml` | Groups, grasp geometry, approach/lift distances, speed |
| `ur5e_robotiq_pick_place/launch/pick_place.launch.py` | Starts the node with the same MoveIt config as move_group (`sim:=isaac` default) |
| `ur5e_robotiq_moveit_config/launch/moveit.launch.py` | + `ExecuteTaskSolutionCapability`, + start tolerance for the gripper |
| `ur5e_robotiq_bringup/config/controllers.yaml` | + `allow_nonzero_velocity_at_trajectory_end: true` |

Why these changes were needed (each one found while testing on mock)
| Problem | Fix |
| :--- | :--- |
| `pick.cartesian_solver` in MTC's Python bindings raises "instance is uninitialized" (Jazzy 0.1.8) | Build pick/place from basic stages (as in the MTC C++ tutorial) instead of the `Pick`/`Place` containers. This also puts our velocity scaling on every motion |
| Python stage handle unusable after `add()` ("instance was disowned") | `setMonitoredStage(...)` is called before the monitored stage is added |
| Place IK: "eef in collision: green_pad - inner_knuckle" ×72 | `GeneratePlacePose` returns the **object's** target pose, so the place IK frame is the object (`ik_frame = red_cube`), not `grasp_tcp` |
| Fingertips would hit the floor/pad | Grasp height from the gripper's real geometry, see below |
| `arm_controller` rejected the Cartesian approach: "Velocity of last trajectory point ... is not zero: -0.000128" | `allow_nonzero_velocity_at_trajectory_end: true` in controllers.yaml |
| (Isaac) fingers stop on the cube at ~0.36 rad, plan says 0.7 → next gripper move rejected as "start point deviates" | `trajectory_execution.allowed_start_tolerance_joints.robotiq_85_left_knuckle_joint: 0.8` (arm keeps the strict default) |
| The camera puts the cube, pad and floor in the Octomap; MTC would refuse to touch them | During the task only the gripper links and the object may touch `<octomap>`; the arm links still avoid it |
| (Isaac) "grasp pose IK: Collision between <octomap> - upper_arm_link" for every grasp: the gripper was approaching sideways, low over the floor | The grasp frame's 180° flip had `orientation.x = 1` but ROS 2 messages default to `w = 1`, giving a 90° turn. Now `x = 1, w = 0`. Mock hid this: without floor voxels a sideways grasp is also valid |
| (Isaac) "Connect: Deviation in joint robotiq_85_left_inner_knuckle_joint: [0] != [0.001]" ×18 | The gripper reads 0.001 rad in Isaac, "open hand" sees that as already open and keeps 0.001, the grasp states use exactly 0, and Connect requires all joints it doesn't plan to match within 1e-4. Fix: Connect plans the gripper too, the SRDF `gripper` group lists the 5 mimic joints, and a `ur_manipulator_with_gripper` group lets move_group execute the merged arm+gripper trajectory. The mimic joints got the knuckle's limits in joint_limits.yaml |
| `gripper_controller`: "Time between points 75 and 76 is not strictly increasing, 7.5 and 7.5" | MoveIt's time parametrization repeats the last point when a motion lasts an exact multiple of 0.1 s. The node drops non-increasing points and sends the solution to `/execute_task_solution` itself |

Gripper geometry (2F-85, measured with forward kinematics on the URDF)
| Knuckle angle | Gap between finger tips | Fingertips reach past `grasp_tcp` |
| :--- | :--- | :--- |
| 0.00 (open) | 8.5 cm | 0.0 cm |
| 0.30 | 5.6 cm | 0.8 cm |
| ~0.36 | 5.0 cm (5 cm cube) | ~0.9 cm |
| 0.70 (`close`) | 1.2 cm | 1.3 cm |
So: objects must be narrower than ~8 cm (use a 5 cm cube, not the 10 cm one from Module 6). `grasp_tcp` is at the fingertip ends; the node grasps with `grasp_tcp` up to `grasp_depth` (1 cm) below the object centre, but never closer than `fingertip_clearance` (1.8 cm) to the object's bottom, so the closed fingers stay ≥ 0.5 cm above the floor/pad.

Verified on mock hardware (separate ROS_DOMAIN_ID, objects added by hand: 5 cm red_cube at (0.5, −0.2), 15×15×2 cm green_pad at (0.5, 0.2))
| Instruction | Result |
| :--- | :--- |
| pick the red cube and place it on the green pad | success, ~9 s planning, ~29 s total, top-down grasp. red_cube ends at (0.50, 0.20, 0.05) = on the pad; nothing left attached; arm back at home |
| same, planned against the live Isaac scene (detected objects + Octomap), plan_only | 5 solutions, ~10 s |
| pick up the red cube and put it at 0.45 -0.25 (plan_only) | 5 solutions planned |
| pick the red cube and place it on the blue pad | "no object 'blue_pad' in the planning scene" |
| move the cube | "could not parse the instruction ..." |

1) Build (once)
conda deactivate
source /opt/ros/jazzy/setup.bash
cd /mnt/moveit/classical
colcon build --symlink-install --packages-select ur5e_robotiq_pick_place ur5e_robotiq_moveit_config ur5e_robotiq_bringup
source install/setup.bash
MTC itself: sudo apt install ros-jazzy-moveit-task-constructor-core ros-jazzy-moveit-task-constructor-capabilities ros-jazzy-moveit-task-constructor-visualization

2) Scene in Isaac (simulation stopped)
red_cube: resize to 5 cm. Transform: Translate 0.5, -0.2, 0.025 · Scale 0.05, 0.05, 0.05.
    Physics so it can be lifted: right-click → Add → Physics → Rigid Body with Colliders Preset. Property → Mass: 0.05 kg.
green_pad: Create → Shape → Cube, rename green_pad. Translate 0.5, 0.2, 0.01 · Scale 0.15, 0.15, 0.02. Make it green (Display Color or an OmniPBR material).
    Add → Physics → Colliders Preset only (static, no rigid body).
Grip friction: Create → Physics → Physics Material (Rigid Body Material), Static/Dynamic Friction 1.0, assign it to red_cube (Property → Physics → Physics Materials on Selected Models).
Save the scene (Script Editor save_as_stage, same file, never over the robot asset).

Or do all of step 2 at once in Window → Script Editor (simulation stopped). It reuses /World/red_cube and /World/green_pad if they exist, otherwise creates them. The colour is a bound UsdPreviewSurface material, because RTX ignores Display Color when a material is bound:
```python
import omni.usd
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

stage = omni.usd.get_context().get_stage()

def colour_material(path, rgb):
    mat = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path + "/Shader")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*rgb))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.5)
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return mat

def box(path, centre, size, rgb):
    prim = stage.GetPrimAtPath(path)
    if not prim.IsValid():
        prim = UsdGeom.Cube.Define(stage, path).GetPrim()
    # replace whatever transform the GUI made with plain translate + scale
    xf = UsdGeom.Xformable(prim)
    xf.ClearXformOpOrder()
    for name in [a.GetName() for a in prim.GetAttributes() if a.GetName().startswith("xformOp:")]:
        prim.RemoveProperty(name)
    local = (UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
             .ComputeUntransformedBound(prim).ComputeAlignedRange().GetSize())
    xf.AddTranslateOp().Set(Gf.Vec3d(*centre))
    xf.AddScaleOp().Set(Gf.Vec3d(*[s / l for s, l in zip(size, local)]))
    UsdGeom.Gprim(prim).CreateDisplayColorAttr([Gf.Vec3f(*rgb)])
    name = path.rsplit("/", 1)[1]
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(colour_material(f"/World/Looks/{name}_colour", rgb))
    UsdPhysics.CollisionAPI.Apply(prim)
    if prim.IsA(UsdGeom.Mesh):
        UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr("convexHull")
    return prim

cube = box("/World/red_cube", (0.5, -0.2, 0.025), (0.05, 0.05, 0.05), (0.8, 0.02, 0.02))
UsdPhysics.RigidBodyAPI.Apply(cube)
UsdPhysics.MassAPI.Apply(cube).CreateMassAttr(0.05)

pad = box("/World/green_pad", (0.5, 0.2, 0.01), (0.15, 0.15, 0.02), (0.05, 0.6, 0.05))
if pad.HasAPI(UsdPhysics.RigidBodyAPI):
    pad.RemoveAPI(UsdPhysics.RigidBodyAPI)   # the pad stays put

# high-friction physics material on the cube and the finger tips
grip = UsdShade.Material.Define(stage, "/World/Looks/grip_physics")
physics = UsdPhysics.MaterialAPI.Apply(grip.GetPrim())
physics.CreateStaticFrictionAttr(1.0)
physics.CreateDynamicFrictionAttr(1.0)
physics.CreateRestitutionAttr(0.0)
targets = [cube] + [p for p in Usd.PrimRange(stage.GetPrimAtPath("/World/ur5e_robotiq"))
                    if "finger_tip_link" in p.GetName() and not p.IsInstanceProxy()]
for prim in targets:
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(grip, UsdShade.Tokens.weakerThanDescendants, "physics")
    print("friction 1.0 on", prim.GetPath())

print("World children:", [p.GetName() for p in stage.GetPrimAtPath("/World").GetChildren()])
omni.usd.get_context().save_stage()
print("saved")
```

3) Run (each in its own terminal, Isaac playing first)
Isaac: open ur5e_robotiq_isaac/ur5e_robotiq_scene.usd → Play
ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac
ros2 launch ur5e_robotiq_perception perception.launch.py
ros2 launch ur5e_robotiq_pick_place pick_place.launch.py
(MoveIt must be restarted once after this module: controllers.yaml and move_group parameters changed.)

4) Instruct
First only plan, and look at it in RViz:
ros2 service call /pick_place ur5e_robotiq_pick_place/srv/PickPlace "{instruction: 'pick the red cube and place it on the green pad', plan_only: true}"
Then execute:
ros2 service call /pick_place ur5e_robotiq_pick_place/srv/PickPlace "{instruction: 'pick the red cube and place it on the green pad'}"
Other forms: "pick up the red cube and put it at 0.5 0.3" (on the floor at x, y).

5) Watch the task in RViz
Panels → Add New Panel → Motion Planning Tasks. Every stage is listed with its solution/failure count; click a failed stage to see why (e.g. "eef in collision", "IK failed").

6) Tuning in Isaac (expected to need a round or two)

First, make the finger linkage rigid (once, simulation stopped). The URDF importer creates the 5 finger mimic joints as *compliant* springs (naturalFrequency 25, dampingRatio 0.005). For these light finger links that spring is far too soft: gravity and contact bend the fingers by 0.3–0.6 rad, and the offset never recovers. Measured here: knuckle 0.0, but left_inner_knuckle +0.27, right_knuckle −0.41, finger tips −0.32/+0.64, so the gripper closed crooked and never held the cube, while RViz (which assumes perfect mimics) showed it carried. PhysX treats a mimic joint as a hard constraint when naturalFrequency ≤ 0 (see PxArticulationReducedCoordinate::createMimicJoint), so in Window → Script Editor:
```python
import omni.usd
stage = omni.usd.get_context().get_stage()
for name in ["right_knuckle", "left_inner_knuckle", "right_inner_knuckle", "left_finger_tip", "right_finger_tip"]:
    joint = stage.GetPrimAtPath(f"/World/ur5e_robotiq/joints/robotiq_85_{name}_joint")
    for attr in ("naturalFrequency", "dampingRatio"):
        joint.GetAttribute(f"physxMimicJoint:rotY:{attr}").Set(0.0)   # <= 0: rigid mimic
    print(name, {a: joint.GetAttribute(f"physxMimicJoint:rotY:{a}").Get()
                 for a in ("gearing", "offset", "naturalFrequency", "dampingRatio")})
omni.usd.get_context().save_stage()
```
Then Play, restart MoveIt, and check that the fingers follow the knuckle: in `ros2 topic echo /isaac_joint_states --once` every robotiq_85_* position should be ±(left_knuckle) within ~0.02.

| Symptom | Fix |
| :--- | :--- |
| RViz shows the cube carried, Isaac's cube never moves; finger joints far from ±knuckle | Rigid mimics, see above |
| Cube slips out while lifting | Raise the knuckle joint's drive stiffness/max force (Stage: joints/robotiq_85_left_knuckle_joint → Drive → Angular), add the friction material, lower cube mass |
| "start point deviates" on the gripper | Restart MoveIt so the new allowed_start_tolerance_joints is loaded |
| Planning fails at "grasp pose IK" | The cube is out of reach or rotated oddly; move it closer (x 0.4–0.6, |y| < 0.3) |
| Planning fails at "approach" or "lift" | Something above the cube; shorten approach_max / lift_max in pick_place.yaml |
| Cube knocked over during approach | Lower velocity_scaling in pick_place.yaml (default 0.2) |
| /detect_object box too big for the cube | Detection includes the arm; start with the arm at home, use a colour word |
