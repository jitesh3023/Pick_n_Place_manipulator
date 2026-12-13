Goal: Creating 1 xacro file that puts a UR5e on a world frame, with a Robotiq 2F-85 on tool0 and and a grasp_tcp frame between
the finger pads.

1) Install the packages-> sudo apt install ros-jazzy-ur-description ros-jazzy-robotiq-description \
  ros-jazzy-joint-state-publisher-gui ros-jazzy-xacro liburdfdom-tools

2) source /opt/ros/jazzy/setup.bash

3) This will launch the ur robot arm 5e 
ros2 launch ur_description view_ur.launch.py ur_type:=ur5e

4) Creating workspace and package
mkdir -p /mnt/moveit/classical/src
cd /mnt/moveit/classical/src
ros2 pkg create --build-type ament_cmake ur5e_robotiq_description
cd ur5e_robotiq_description
rm -rf include src
mkdir urdf launch

5) created the ur5e_robotiq.urdf.xacro in the urdf folder. This xacro has ur5e arm, 2f-85, and the grasp point between the fingers

6) Now creating the launch file which does 3 things->
    a) Starts robot_state_publisher: converts the xacro into the robot model and publishes all the TF frames
    b) Start joint_state_publisher_gui: gives sliders to move the joints, since there's no controller yet
    c) RViz: which shows the robot

7) build
source /opt/ros/jazzy/setup.bash
cd /mnt/moveit/classical
colcon build --symlink-install
source install/setup.bash

8) ros2 launch ur5e_robotiq_description view_robot.launch.py

RViz is empty only because it opened with its default settings. The Fixed Frame is set to map, which doesn't exist in your robot, so RViz shows a red error and no displays. 
Set it up like this:

Fixed Frame: in the Displays panel, click the value map next to Fixed Frame, delete it, type world and press Enter. The red error should go away.
Robot: click Add at the bottom left, choose RobotModel under the By display type tab, and click OK. Expand RobotModel and set Description Topic to /robot_description. The arm and gripper should appear.
Frames: click Add, choose TF, and click OK. Expand TF → Frames, untick All Enabled, then tick only tool0 and grasp_tcp.


9) Once it looks right, save the setup with File → Save Config As to /mnt/moveit/classical/src/ur5e_robotiq_description/rviz/view_robot.rviz (run mkdir rviz in the package folder first) so you don't repeat these steps. 

10) rebuild so that the new rviz is launched with the final saved config
cd /mnt/moveit/classical
colcon build --symlink-install
source install/setup.bash
ros2 launch ur5e_robotiq_description view_robot.launch.py

11) To check if the grasp point is where we have defined it in the xacro which is 0.15m straight out from the flange with no rotation-> ros2 run tf2_ros tf2_echo tool0 grasp_tcp

11) For every subsequent run do this steps
source /opt/ros/jazzy/setup.bash
source /classical/install/setup.bash
ros2 launch ur5e_robotiq_description view_robot.launch.py