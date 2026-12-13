Module 5: Cameras + Octomap
Goal: an RGB-D camera in Isaac Sim sends a point cloud to MoveIt. MoveIt turns it into an Octomap, a voxel map of occupied space, and plans around what it sees.

Done when: you put a box in Isaac Sim that MoveIt was never told about, plan home → up, and the path goes around the box.

Isaac camera ─> /camera/depth_pcl (PointCloud2, frame scene_camera_optical)
                      │
static TF  world ─> scene_camera_optical
                      │
move_group: PointCloudOctomapUpdater ─> removes the robot's own links ─> Octomap ─> collision checking
text

Sub-step	Change	Done when
5.1 Camera in Isaac	Camera prim + ROS 2 Camera Action Graph, saved in the scene	/camera/depth_pcl publishes
5.2 Camera TF	One static_transform_publisher in bringup.launch.py	The point cloud lines up with the scene in RViz
5.3 Octomap	config/sensors_3d.yaml + one line in moveit.launch.py	RViz shows voxels on the box and the floor, none on the arm
5.4 Test	A box in the arm's path	The plan goes around it




There are no new packages. The camera pose lives in a static TF instead of the URDF, so you don't need to re-export or re-import the robot. This is also how a calibrated camera on a real robot is usually set up.

Camera choice: one fixed camera looking straight down. It's the simplest setup to get right, because the camera frame lines up cleanly with the world axes. Module 6 can reuse the same RGB and depth images. A wrist camera can come later.

5.1 Add the camera in Isaac Sim
    a) Open the scene with File → Open → ur5e_robotiq_isaac/ur5e_robotiq_scene.usd.
    b) Add a camera with Create → Camera. Rename it scene_camera and make sure it sits directly under /World.
    c) Place it in the Property → Transform section:
    Translate: 0.5, 0.0, 1.5, which is 1.5 m above a point 0.5 m in front of the robot.
    Rotate: 0, 0, 0. An Isaac camera with no rotation looks straight down the world −Z axis, toward the floor.
    d) Check it with the viewport's camera dropdown, by choosing scene_camera. You should see the robot and floor from above.
    e) With the simulation stopped, create the camera graph: Tools → Robotics → ROS 2 OmniGraphs → Camera. Field names may differ slightly from this table.
    Field	Value
    Graph Path	/Graph/ROS_Camera
    Camera Prim	/World/scene_camera
    Node Namespace	camera
    Frame Id	scene_camera_optical
    RGB	Checked (needed in Module 6)
    Depth	Checked
    Depth Point Cloud	Checked, giving /depth_pcl
    Camera Info	Checked
    f) Set the resolution to 640×480. If the dialog doesn't offer a resolution, open the graph in the Action Graph editor. Click the Isaac Create Render Product node and set width and height there.
    This matters on a 4 GB GPU. 640×480 produces about 300,000 points per frame, so keeping the resolution down saves both GPU memory and CPU time in the Octomap step.
    g) Save the scene, using the same file and the same rule as before: never save over the robot asset.
    Press the play button

5.2 This will tell ROS where the camera is, so the point cloud from isaac lands in the right 
place in Rviz.
    a) Read the camera's pose in Isaac. In the Stage tree, click scene_camera and look
    at Property -> Transform
    Field	Expected
    Translate	0.5, 0.0, 1.5
    Rotate	0, 0, 0
    b) Add the static TF to bringup.launch.py. Open /mnt/moveit/classical/src/ur5e_robotiq_bringup/launch/bringup.launch.py
    Add the static tf node to the list inside return LaunchDescription([...]), next to robot_state_publisher
    and the other nodes. Why roll = π: the Isaac camera looks down world −Z, with the top of the image toward world +Y. A ROS camera frame puts z forward, x right and y down in the image. Relative to world, that's x = +X, y = −Y, z = −Z, which is a 180° turn about X.
    c) Launch in terminal 2
    source /opt/ros/jazzy/setup.bash
    source /mnt/moveit/classical/install/setup.bash
    ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac
    d) check the TF in terminal 3
    ros2 run tf2_ros tf2_echo world scene_camera_optical
    e) Show the cloud in Rviz
    Set Global Options -> Fixed Frame to world.
    Click Add -> By topic -> /camera/depth_pcl -> PointCloud2
    In that display, set: size(m)= 0.01, color transformer: AxisColor with Axis = z

5.3 Octomap
    a) created sensors_3d.yaml and modified 2 lines in moveitt.launch.py
    b)Install the moveit perception package which has octomap updater
    sudo apt install ros-jazzy-moveit-ros-perception
    check
    source /opt/ros/jazzy/setup.bash
    source /mnt/moveit/classical/install/setup.bash
    ros2 pkg prefix moveit_ros_perception
    In /mnt/moveit/classical/src/ur5e_robotiq_moveit_config/package.xml, add this next to the other <exec_depend> lines
    c) ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac
    d) build, launch, check in terminal 1
    cd /mnt/moveit/classical
    colcon build --symlink-install --packages-select ur5e_robotiq_moveit_config
    source install/setup.bash
    # Isaac: Play first -> In Isaac: File → Open → ur5e_robotiq_isaac/ur5e_robotiq_scene.usd
    In Isaac: press Play
    In terminal 2
    ros2 launch ur5e_robotiq_moveit_config moveit.launch.py sim:=isaac
    In terminal 3
    ros2 param get /move_group octomap_frame          # world
    ros2 topic hz /camera/depth_pcl_filtered          # ~2 Hz
    ros2 topic info /camera/depth_pcl
    ros2 topic hz /camera/depth_pcl_filtered
    e) In RViz:
    Open MotionPlanning → Scene Geometry.
    Set Octomap Render/ Voxel Rendering to Occupied Voxels and Octomap Coloring/ Voxel Coloring to Z-Axis.
    Turn off the PointCloud2 display for a moment.
    
5.4 Test the path planning with obstacle avoidance
    a) add a cube in isaac sim
    Create -> Shape -> Cube, scale 0.2, no physics
    b) we can see the octomap/ voxels of the ground and the cube in Rviz
    if not clear octomap this refreshes it
    c) Plan and execute to see the difference first plan and execute without 
    obstacle and then with obstacle

Troubleshooting: RViz arm doesn't match Isaac, voxels on the arm, Plan & Execute fails
All three have one cause: MoveIt was launched before pressing Play in Isaac.
- With use_sim_time, the controller manager can only switch controllers on once Isaac's /clock is running. The spawner timed out ("Switch controller timed out after 5 seconds"), so arm_controller and gripper_controller were never loaded and joint_state_broadcaster stayed inactive.
- No /joint_states → RViz draws the default zero pose, robot_state_publisher has no TF for the arm links ("Missing transform for shape mesh ..."), and the Octomap self-filter can't remove the arm, so the arm gets voxels.
Check:  ros2 control list_controllers      -> all 3 must be active
Fix:    Press Play in Isaac first, then launch. (bringup.launch.py now waits up to 30 s with --switch-timeout 30.)
        If it already happened, with Isaac playing:
        ros2 run controller_manager spawner joint_state_broadcaster arm_controller gripper_controller
Then in RViz: MotionPlanning → Planning → Clear octomap (old arm voxels stay until cleared), and set Start State to <current>, Goal State to <up>.

Troubleshooting: "Missing transform for shape mesh with handle N" keeps repeating (controllers are active)
Cause: the camera's timestamps lag Isaac's /clock. The Camera graph shortcut creates its publishers with resetSimulationTimeOnStop = True, so camera time restarts at 0 on every Stop, while /clock and the joint states keep counting. After Stop → Play, every point cloud is stamped (time before the Stop) seconds in the past. Once that is more than 10 s, move_group's TF buffer no longer has the arm pose at the cloud's stamp, so the self-filter fails on every cloud and the arm can get voxels.
Seen here: every /camera/* message was stamped 11.63 s behind /clock.
Fix (once, simulation stopped), in the Script Editor:
    import omni.usd
    stage = omni.usd.get_context().get_stage()
    for prim in stage.Traverse():
        if str(prim.GetPath()).startswith("/Graph"):
            attr = prim.GetAttribute("inputs:resetSimulationTimeOnStop")
            if attr and attr.IsValid():
                attr.Set(False)
                print(prim.GetPath(), attr.Get())
    omni.usd.get_context().save_stage()
Then Play and relaunch MoveIt. Check that the camera stamp matches /clock:
    ros2 topic echo /camera/camera_info --once --field header.stamp
    ros2 topic echo /clock --once
