import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node
from moveit_configs_utils import MoveItConfigsBuilder

def generate_launch_description():
    bringup = get_package_share_directory('ur5e_robotiq_bringup')
    moveit_pkg = get_package_share_directory('ur5e_robotiq_moveit_config')

    moveit_config = (MoveItConfigsBuilder("ur5e_robotiq", package_name="ur5e_robotiq_moveit_config")
                    .robot_description(
                        file_path = os.path.join(bringup, "urdf", "ur5e_robotiq_control.urdf.xacro"),
                        mappings = {"sim": "mock"}
                    )
                    .planning_pipelines(pipelines=["ompl"]) # ompl (open motion planning library) is the default pathfinding engine
                    .to_moveit_configs()
    )
    return LaunchDescription([
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(bringup, "launch", "bringup.launch.py")),
            launch_arguments={"sim": "mock", "rviz": "false"}.items()),
        Node(package="moveit_ros_move_group",
             executable="move_group",
             output="screen",
             parameters=[moveit_config.to_dict()]
        ),
        Node(package="rviz2",
             executable="rviz2",
             output="log",
             arguments=["-d", os.path.join(moveit_pkg, "config", "moveit.rviz")],
             parameters=[moveit_config.robot_description, moveit_config.robot_description_semantic, moveit_config.robot_description_kinematics, moveit_config.planning_pipelines, moveit_config.joint_limits]),
    ])