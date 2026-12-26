import os
from ament_index_python.packages import get_package_share_directory, get_package_prefix
from launch import LaunchDescription
from launch.conditions import IfCondition, UnlessCondition
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from moveit_configs_utils import MoveItConfigsBuilder

def launch_setup(context):
    sim = LaunchConfiguration("sim").perform(context)
    use_sim_time = sim == "isaac"
    bringup = get_package_share_directory('ur5e_robotiq_bringup')
    moveit_pkg = get_package_share_directory('ur5e_robotiq_moveit_config')

    moveit_config = (MoveItConfigsBuilder("ur5e_robotiq", package_name="ur5e_robotiq_moveit_config")
                    .robot_description(
                        file_path = os.path.join(bringup, "urdf", "ur5e_robotiq_control.urdf.xacro"),
                        mappings = {"sim": sim}
                    )
                    .planning_pipelines(pipelines=["ompl"]) # ompl (open motion planning library) is the default pathfinding engine
                    .sensors_3d(file_path="config/sensors_3d.yaml")
                    .to_moveit_configs()
    )
    # Jazzy 2.12.4 can unload this plugin before rclcpp destroys its callback
    # groups. Retain the library through process exit, only in move_group.
    manager = os.path.join(get_package_prefix("moveit_simple_controller_manager"),
                           "lib", "libmoveit_simple_controller_manager.so")
    env = {}
    if use_sim_time and os.path.isfile(manager):
        env["LD_PRELOAD"] = os.pathsep.join(filter(None, (manager, os.getenv("LD_PRELOAD"))))
    return [
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(bringup, "launch", "bringup.launch.py")),
            condition=UnlessCondition(LaunchConfiguration("move_group_only")),
            launch_arguments={"sim": sim, "rviz": "false", "use_sim_time": str(use_sim_time)}.items()),
        Node(package="moveit_ros_move_group",
             executable="move_group",
             additional_env=env,
             output="screen",
             parameters=[moveit_config.to_dict(), {"use_sim_time": use_sim_time},
                         {"octomap_frame": "world", "octomap_resolution": 0.01 if use_sim_time else 0.02},
                         # Module 7: lets MTC send its solutions to move_group for execution
                         {"capabilities": "move_group/ExecuteTaskSolutionCapability ur5e_pick/LockedSceneService",
                          "disable_capabilities": "move_group/MoveGroupGetPlanningSceneService"},
                         # the fingers stop on the object short of the planned "close" position,
                         # so don't reject the next gripper motion for not starting at 0.7 rad
                         {"trajectory_execution.allowed_start_tolerance_joints.robotiq_85_left_knuckle_joint": 0.8}]
        ),
        Node(package="rviz2",
             condition=IfCondition(LaunchConfiguration("rviz")),
             executable="rviz2",
             output="log",
             arguments=["-d", os.path.join(moveit_pkg, "config", "moveit.rviz")],
             parameters=[moveit_config.robot_description, moveit_config.robot_description_semantic, moveit_config.robot_description_kinematics, moveit_config.planning_pipelines, moveit_config.joint_limits, {"use_sim_time": use_sim_time}]),
    ]

def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("sim", default_value="mock", choices=["mock", "isaac"]),
        DeclareLaunchArgument("move_group_only", default_value="false"),
        DeclareLaunchArgument("rviz", default_value="true"),
        OpaqueFunction(function=launch_setup),
    ])
