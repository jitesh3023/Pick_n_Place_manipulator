Goal: The same arm_controller and gripper_controller from Module 2 (and the same MoveIt from Module 3) drive the UR5e + 2F-85 inside Isaac Sim instead of mock hardware.
Done when: In RViz, Plan & Execute moves the simulated arm in Isaac, and the gripper opens/closes from the MoveIt `gripper` group.

Difference between Module 2/3 and Module 4
Only one thing changes: the hardware plugin inside ros2_control.
- mock (`mock_components/GenericSystem`): copies every command straight into the state. Nothing is simulated.
- isaac (`topic_based_ros2_control/TopicBasedSystem`): publishes the commands on a topic, and reads the state back from another topic. Isaac Sim's physics sits in between.

The controllers, `controllers.yaml`, the SRDF, and MoveIt don't know or care which one is running. That switch was already put in the Module 2 xacro (`sim:=mock|isaac`).

```text
MoveIt ──action──> arm_controller / gripper_controller (ros2_control)
                          │ write()                     ▲ read()
                          ▼                             │
                /isaac_joint_commands          /isaac_joint_states
                          │                             ▲
                          ▼                             │
       Isaac: ROS2 Subscribe JointState ─> Articulation Controller ─> PhysX ─> ROS2 Publish JointState
                                         Isaac also publishes /clock
```

| Term | Kind | Role |
| :--- | :--- | :--- |
| `TopicBasedSystem` | ros2_control hardware plugin | Sends commands to `/isaac_joint_commands`, reads `/isaac_joint_states` |
| URDF importer | Isaac extension | Turns the URDF into a USD articulation with joint drives |
| Articulation Root | USD prim | The prim Isaac uses to address the whole robot |
| Joint drive (stiffness/damping) | PhysX | A PD position controller per joint inside the simulator |
| Mimic joint | PhysX | Makes the 5 passive finger joints follow `robotiq_85_left_knuckle_joint` |
| `/clock` + `use_sim_time` | ROS time | All ROS nodes follow Isaac's simulated time, so pausing Isaac pauses ROS time too |

What changed in the code for this module
| File | Change |
| :--- | :--- |
| `ur5e_robotiq_bringup/launch/bringup.launch.py` | New `use_sim_time` arg; defaults to `true` when `sim:=isaac` |
| `ur5e_robotiq_moveit_config/launch/moveit.launch.py` | New `sim` arg (was hard-coded to `mock`), passes `use_sim_time` to `move_group` and RViz |
| `ur5e_robotiq_bringup/scripts/export_isaac_urdf.py` | Expands the xacro into a plain URDF with absolute mesh paths for Isaac |
| `.gitignore` | Ignores `classical/src/external/` (third-party source checkouts) |

`sim:=mock` still works exactly as in Module 3 (default).

1) Install topic_based_ros2_control (from source, there is no Jazzy apt package)
source /opt/ros/jazzy/setup.bash
mkdir -p /mnt/moveit/classical/src/external
cd /mnt/moveit/classical/src/external
git clone https://github.com/PickNikRobotics/topic_based_ros2_control.git
cd /mnt/moveit/classical
rosdep install --from-paths src/external --ignore-src -y
colcon build --symlink-install
source install/setup.bash

Check that the plugin is visible:
ros2 pkg prefix topic_based_ros2_control

2) Export the URDF for Isaac
Isaac's importer can't read `.xacro`, and `start-isaac.sh` clears the ROS package paths, so `package://` mesh links would not resolve. The script expands the xacro and replaces every `package://<pkg>/` with the absolute share path.
ros2 run ur5e_robotiq_bringup export_isaac_urdf.py    -> writes /mnt/moveit/classical/isaac/ur5e_robotiq_isaac.urdf (not /tmp: it is wiped on reboot)
grep -c "package://" /mnt/moveit/classical/isaac/ur5e_robotiq_isaac.urdf    -> should print 0

Note: this is the Module 1 description (no `<ros2_control>` tag). Isaac doesn't need it; ros2_control stays on the ROS side.
The script also turns the 4 `continuous` Robotiq mimic finger joints into `revolute` joints with limits copied from `robotiq_85_left_knuckle_joint` (× the mimic multiplier). Without this, pressing Play gives: `Usd Physics: the revolute joint ... needs a finite limit set to be used by the mimic joint feature`.

3) Start Isaac Sim (terminal 1)
bash /mnt/moveit/VLA/scripts/start-isaac.sh
Wait for `Isaac Sim Full App is loaded.` in the log. File → New for an empty stage.

4) Import the robot
File → Import → select `/mnt/moveit/classical/isaac/ur5e_robotiq_isaac.urdf`. Use these options:

Option names as they appear in the Isaac Sim 5.1 import panel:

| Section | Option | Value | Why |
| :--- | :--- | :--- | :--- |
| Model | Referenced Model | Selected (default) | Writes the robot USD to `classical/isaac/ur5e_robotiq_isaac/` and references it into the scene |
| Links | Static Base | Selected | The robot is bolted to `world`; it must not fall over |
| Links | Default Density | 0.0 | 0 = use the masses/inertias from the URDF |
| Joints & Drives | Ignore Mimic | Unchecked | The 5 finger joints follow the knuckle inside PhysX |
| Joints & Drives | Joint Configuration | Natural Frequency | Isaac computes stiffness/damping from each joint's inertia |
| Joints & Drives | Drive Type | Force | Physically correct drive (Acceleration ignores link mass) |
| Joint table | Target: 6 arm joints + `robotiq_85_left_knuckle_joint` | Position | ros2_control sends positions |
| Joint table | Target: the 5 other finger joints | Mimic | Only the knuckle is commanded |
| Joint table | Natural Frequency | 25 (default) | Stiff enough to track trajectories |
| Joint table | Damping Ratio | **1.0** (default 0.005 is too low) | 0.005 makes every joint oscillate around its target; 1.0 is critically damped |
| Colliders | Collision From Visuals | Unchecked | The URDF already has collision meshes |
| Colliders | Collider Type | Convex Hull | Good enough for now; revisit for grasping in Module 7 |
| Colliders | Allow Self-Collision | Unchecked | Neighbouring links overlap slightly; MoveIt already handles self collision |

Scroll the joint table: it has 12 rows (6 arm joints, 1 knuckle, 5 mimic finger joints), and only about 5 are visible at a time.

Then add a floor: Create → Physics → Ground Plane.

Find the articulation root: in the Stage tree click the robot prims and look in the Property panel for the "Articulation Root" section (here: `/World/ur5e_robotiq/root_joint`, the prim whose Property panel shows Physics → Articulation Root with Articulation Enabled ticked). Write it down, it is used below.

5) Action Graph: joint states and commands
Same shortcut as in VLA/README.md section 5, but with the topic names from the `isaac` branch of `ur5e_robotiq_control.urdf.xacro`.
With the simulation stopped, open Tools → Robotics → ROS 2 OmniGraphs → Joint States:

| Field | Value |
| :--- | :--- |
| Add to an existing graph? | Unchecked |
| Graph Path | `/Graph/ROS_JointStates` |
| Node Namespace | Empty |
| Articulation Root | the path from step 4 |
| Publisher | Checked |
| Publisher Topic | `/isaac_joint_states` |
| Subscriber | Checked |
| Subscriber Topic | `/isaac_joint_commands` |
| Move Robot? | Checked |

Press OK

This gives On Playback Tick, ROS2 Context, Isaac Read Simulation Time, ROS2 Publish Joint State, ROS2 Subscribe Joint State, and Articulation Controller. Check the Articulation Controller's Target Prim is the articulation root: Window → Graph Editors → Action Graph → Edit Action Graph → `/Graph/ROS_JointStates`, click the Articulation Controller node, and in Property → Inputs, Target Prim should be `/World/ur5e_robotiq/root_joint` (if empty, Add Target → `root_joint`).

6) Action Graph: clock
Tools → Robotics → ROS 2 OmniGraphs → Clock, Graph Path `/Graph/ROS_Clock`, topic `/clock`. OK.

7) Save the scene
Stop the simulation, File → Save As → `/mnt/moveit/classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd`.
If the Save button stays greyed out, use Window → Script Editor instead:
```python
import omni.usd
omni.usd.get_context().save_as_stage("/mnt/moveit/classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd")
```
Never save the scene over `ur5e_robotiq_isaac/ur5e_robotiq_isaac.usd`. That is the robot asset the scene references; overwriting it makes the file reference itself and the robot disappears. If it happens, re-import the URDF into a fresh stage (File → New) to regenerate the asset, then open the scene again. The scene lives inside the `ur5e_robotiq_isaac/` folder, so never delete that folder.
Next time just File → Open this file; steps 2 to 6 don't need to be repeated (unless the URDF changes).

8) Check Isaac → ROS (terminal 2)
Press Play in Isaac first.
source /opt/ros/jazzy/setup.bash
source /mnt/moveit/classical/install/setup.bash
ros2 topic echo /isaac_joint_states --once    -> all arm + finger joints with positions
ros2 topic echo /clock --once                 -> sim time ticking

9) Launch ros2_control + MoveIt against Isaac (terminal 2)
Run ONE of these, not both (moveit.launch.py already includes bringup.launch.py; two would start two controller managers fighting over Isaac):

Normal use, MoveIt + RViz (includes bringup):
ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac

Or, only to test the controllers without MoveIt, like Module 2:
ros2 launch ur5e_robotiq_bringup bringup.launch.py sim:=isaac

10) Verify (terminal 3)
ros2 control list_controllers     -> the same 3 controllers, all active
ros2 topic hz /isaac_joint_commands

Same Module 2 commands, now moving Isaac:
ros2 action send_goal /arm_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: [shoulder_pan_joint, shoulder_lift_joint, elbow_joint, wrist_1_joint, wrist_2_joint, wrist_3_joint], points: [{positions: [0.0, -1.57, 1.57, -1.57, -1.57, 0.0], time_from_start: {sec: 4}}]}}"
ros2 action send_goal /gripper_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: [robotiq_85_left_knuckle_joint], points: [{positions: [0.7], time_from_start: {sec: 1}}]}}"

Then in RViz (MotionPlanning → Planning tab):
- ur_manipulator: Goal State `home` → Plan & Execute, then `up` → Plan & Execute
- gripper: Goal State `close` → Plan & Execute, then `open`
The arm in Isaac and the arm in RViz must end in the same pose.

Order matters
- Press Play in Isaac before launching ROS. Isaac imports the arm with all joints at 0 (stretched out). When the controllers start they hold whatever pose Isaac reports, so the first thing to do is plan to `home`.
- If Isaac is stopped (not paused), it resets the robot and the clock jumps back. Ctrl+C the ROS launch, press Play, launch again.
- Pausing is fine: sim time stops, so the controllers just wait.
Summary
Module 4 replaced the mock hardware with Isaac Sim. MoveIt, the SRDF, and the controllers from Modules 2 and 3 are unchanged; only the ros2_control hardware plugin was switched with `sim:=isaac`.

MoveIt does not talk to Isaac directly. The chain is:
1. MoveIt plans a trajectory and sends it to `arm_controller` / `gripper_controller` over the `follow_joint_trajectory` action (same as Module 3).
2. The controllers run inside ros2_control. Its hardware plugin, `TopicBasedSystem`, turns their output into ROS 2 topics.
3. Isaac Sim simulates the robot with PhysX and talks to ROS 2 through two Action Graphs.

| Topic | Publisher | Subscriber | Carries |
| :--- | :--- | :--- | :--- |
| `/isaac_joint_commands` | ros2_control (`TopicBasedSystem`) | Isaac (ROS2 Subscribe Joint State → Articulation Controller) | Target joint positions |
| `/isaac_joint_states` | Isaac (ROS2 Publish Joint State) | ros2_control (`TopicBasedSystem`) | Measured joint positions, velocities and efforts |
| `/clock` | Isaac (ROS_Clock graph) | All ROS nodes (`use_sim_time: true`) | Simulation time |

Problems fixed on the way
| Problem | Fix |
| :--- | :--- |
| Isaac segfaulted at startup (RTX renderer) | NVIDIA driver 595 → 580 (Isaac 5.1 supports the 580 branch), held with `apt-mark hold` |
| apt: not enough free space | Freed `/` (journal vacuum, old snap revisions, `apt clean`) |
| URDF in `/tmp` disappeared after reboot | Export script now writes to `classical/isaac/` |
| Joints oscillate (importer default damping ratio 0.005) | Damping Ratio 1.0 on the 7 Position joints at import |
| Scene saved over the robot asset → robot vanished (USD cycle) | Re-import; save the scene to its own file |
| "Revolute joint needs a finite limit" for mimic joints | Export script turns the 4 `continuous` Robotiq mimic joints into `revolute` with limits |
| "PhysxMimicJointAPI must have exactly 1 referenceJoint" | Script Editor fix (copy the mimic setup from `right_knuckle_joint`); a fresh import from the fixed URDF avoids it |
| Plan & Execute "SUCCEEDED" but Isaac didn't move | Isaac subscribed to `/isaac_joint_command` (missing `s`); renamed to `/isaac_joint_commands` |
