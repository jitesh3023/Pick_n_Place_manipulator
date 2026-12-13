Goal: Here we will replace the sliders with real controllers. We will separate controllers for arm and gripper. This will move the them whenever we send trajectories to them.
For this we will create new package called ur5e_robotiq_bringup which will hold three things:
a) A xacro file-> It will wrap our robot defined in module 1 and add one ros2_control block which declares which joints are controlled and by what. A sim:=mock|isaac switch which selects the hardware plugin.
b) A controller yaml-> It defines joint_state_broadcaster, arm_controller for the 6 ur arm joints and gripper_controller for the knuckle joint
c) A launch file-> It starts robot_state_publisher, the controller manager, 3 controllers and rviz

1) Install ros2 control
sudo apt install ros-jazzy-ros2-control ros-jazzy-ros2-controllers
ros-jazzy-ros2-control provides controller_manager and ros2_control_node
ros-jazzy-ros2-controllers provides joint_state_broadcaster and joint_trajectory_controller.
robot_state_publisher, xacro, rviz2 come from the desktop install.

2) Create the package
cd /mnt/moveit/classical/src
ros2 pkg create --build-type ament_cmake ur5e_robotiq_bringup
cd ur5e_robotiq_bringup
rm -rf include src
mkdir urdf config launch

3) controller_yaml content description:
    ![alt text](/Docs/classical_docs/Images/controller_flowchart.png)
    a) Controller:- A controller is a plugin that reads from or writes to hardware interfaces. It's lifecycle is: loaded, configured, active. The spwaner tool runs steps for you.
    b) ros2_control_node:- This process runs everything. It loads the robot description the urdf, the hardware plugin, and the controllers, then runs a fixed-rate loop: read hardware, run controllers, write commands. I start it once from the launch file
    c) arm_controller and gripper_controller:- These are the named instances of the joint_trajectory_controller type. arm_controller drives the 6 arm joints, and the gripper_controller drives the knuckle.
    d) joint_trajectory_controller (type) This is the algorithm that executes trajectories. It accepts a list of timed waypoints through the follow_joint_trajectory action, interpolates between them, and writes target positions to the command interfaces.
    e) Joint_state_broadcaster This is a controller with no commands. It reads the joints' state interfaces and publishes sensor_msgs/JointState on /joint_states. robot_state_publisher and RViz depend on that topic to show the robot's pose.


| Term | Kind | Role |
| :--- | :--- | :--- |
| `ros2_control_node` | process | Runs the controller manager and the loop |
| `controller_manager` | component | Loads, starts, and stops controllers |
| `joint_state_broadcaster` | controller | Publishes `/joint_states` |
| `joint_trajectory_controller` | controller type | Executes trajectories |
| `arm_controller` | instance | Trajectory controller for the arm |
| `gripper_controller` | instance | Trajectory controller for the gripper |

4) After writing the launch file, controller.yaml, and urdf and modifying package.xmal and CmakeList.txt
    source /opt/ros/jazzy/setup.bash
    cd /mnt/moveit/classical
    colcon build --symlink-install
    source install/setup.bash

5) Launch
    ros2 launch ur5e_robotiq_bringup bringup.launch.py

6) Now in the second terminal we will run the controller
source /opt/ros/jazzy/setup.bash
source /mnt/moveit/classical/install/setup.bash
ros2 control list_controllers -> This will just list all the controller which are 3 here

7) Move the arm: rotate the base about 30deg over 3sec
ros2 action send_goal /arm_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: [shoulder_pan_joint, shoulder_lift_joint, elbow_joint, wrist_1_joint, wrist_2_joint, wrist_3_joint], points: [{positions: [0.5, -1.57, 1.57, -1.57, -1.57, 0.0], time_from_start: {sec: 3}}]}}"

where -> 
a) ros2 action send_goal -> sends one goal to an action server and waits for the result
b) /arm_controller/follow_joint_trajectory -> The action server's name
c) control_msgs/action/FolowJointTrajectory -> The action type: package control_msgs, action FollowJointTrajectory. Both sides must use the same type

8) Close the gripper and then open it
ros2 action send_goal /gripper_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory '{trajectory: {joint_names: [robotiq_85_left_knuckle_joint], points: [{positions: [0.7], time_from_start: {sec: 1}}]}}'

ros2 action send_goal /gripper_controller/follow_joint_trajectory control_msgs/action/FollowJointTrajectory "{trajectory: {joint_names: [robotiq_85_left_knuckle_joint], points: [{positions: [0.0], time_from_start: {sec: 1}}]}}"
