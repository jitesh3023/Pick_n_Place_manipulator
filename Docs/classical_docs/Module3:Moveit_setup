Difference between Module 2 and 3
Module2 (ros2_control) is the low-level hardware interface that knows how to move the motors
Module3 (Moveit) is the high-level motion planner that figures out where the arm should move to reach a goal without hitting anything
Basically Module2 is the executor and Module3 is the planner.

Module2: ros2_control does not know what the robot looks like in 3D space, where obstacles are, or how to reach a Cartesian(x, y, z) point. It only deals with joint values which I pass i.e, angles. It loads the arm_controller and gripper_controller and expects the raw list of each joint angles over time.

Module3: Moveit sits on top of ros2_control. It understands the 3D geometry of UR5e and 2F-85 and the environment. Its SRDF (Semantic robot description format) defines planning groups eg ur_manipulator, gripper, named poses like home, ready etc and which links can safely touch each other ie. self-collision matrix. It's IK solver converts a 3D target pose into specific joint angles. Its planners (OMPL/Pilz) calculates a smooth, collision free path of intermediate joint waypoints from the current state to the target pose.

How module3 talks to module2:- Once moveit finishes calculating a valid trajectory, it acts as an action client and hands that trajectory off to the arm_controller and gripper_controller.

Goal:- In Rviz, drag the gripper's marker the end effector, click on plan and execute and then the arm should move from current state to target through controllers- arm_controller and gripper_controller along with open adn closing of the gripper via moveit.


| File | Purpose |
| :--- | :--- |
| `config/ur5e_robotiq.srdf` | Planning groups (`ur_manipulator` up to `grasp_tcp`, and `gripper`), named poses (`home`, `up`, `open`, `close`), and the self-collision matrix |
| `config/kinematics.yaml` | IK solver for the arm |
| `config/joint_limits.yaml` | Acceleration limits; MoveIt needs these to time trajectories |
| `config/moveit_controllers.yaml` | Tells MoveIt which controllers execute which joints |
| `launch/moveit.launch.py` | Reuses the Module 2 bringup, then adds `move_group` and RViz |


1) Create Package-
source /opt/ros/jazzy/setup.bash
cd /mnt/moveit/classical/src
ros2 pkg create --build-type ament_cmake ur5e_robotiq_moveit_config
cd ur5e_robotiq_moveit_config
rm -rf include src
mkdir config launch

2) self collision
We have to convert the .urdf.xacro to .urdf because collisions_updater can't read .xacro file. It needs the fully expanded robot, with every link, mesh and joints written out, I expanded the xacro into a temporary urdf.
collision_updater read 2 files:
    a) the urdf, for the shapes: every link's collision mesh and how the joints move.
    b) the srdf, for your groups and poses, so it could add to that file without losing them

cd /mnt/moveit/classical/src/ur5e_robotiq_moveit_config
source /opt/ros/jazzy/setup.bash
source /mnt/moveit/classical/install/setup.bash
xacro ../ur5e_robotiq_description/urdf/ur5e_robotiq.urdf.xacro > /tmp/ur5e_robotiq.urdf
ros2 run moveit_setup_assistant collisions_updater \
  --urdf /tmp/ur5e_robotiq.urdf \
  --srdf config/ur5e_robotiq.srdf \
  --output config/ur5e_robotiq.srdf
grep -c disable_collisions config/ur5e_robotiq.srdf

3) Build and launch
source /opt/ros/jazzy/setup.bash
cd /mnt/moveit/classical
colcon build --symlink-install
source install/setup.bash
ros2 launch ur5e_robotiq_moveit_config moveit.launch.py

4) Next, add the MoveIt panel in RViz:
Click Add at the bottom left, choose MotionPlanning, and click OK.
Untick RobotModel so the robot isn't drawn twice.
Under MotionPlanning → Planning Request, make sure Planning Group is ur_manipulator. A draggable marker should appear at the gripper.
Save with File → Save Config As to /mnt/moveit/classical/src/ur5e_robotiq_moveit_config/config/moveit.rviz, overwriting the existing file.
Then run the first planning test (Step 11). In the MotionPlanning panel's Planning tab, set Goal State to up and click Plan & Execute.