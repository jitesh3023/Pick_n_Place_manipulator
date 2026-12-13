import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from moveit_configs_utils import MoveItConfigsBuilder


def launch_setup(context):
    sim = LaunchConfiguration("sim").perform(context)
    bringup = get_package_share_directory("ur5e_robotiq_bringup")
    pkg = get_package_share_directory("ur5e_robotiq_pick_place")
    # Same robot model and planners as move_group, so MTC plans with identical settings
    moveit_config = (MoveItConfigsBuilder("ur5e_robotiq", package_name="ur5e_robotiq_moveit_config")
                     .robot_description(file_path=os.path.join(bringup, "urdf", "ur5e_robotiq_control.urdf.xacro"),
                                        mappings={"sim": sim})
                     .planning_pipelines(pipelines=["ompl"])
                     .to_moveit_configs())
    return [Node(package="ur5e_robotiq_pick_place", executable="pick_place.py", output="screen",
                 parameters=[moveit_config.to_dict(),
                             os.path.join(pkg, "config", "pick_place.yaml"),
                             {"use_sim_time": sim == "isaac",
                              # without the camera (mock) there is no /detect_object
                                   "use_detection": sim == "isaac"}])]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument("sim", default_value="isaac", choices=["mock", "isaac"]),
        OpaqueFunction(function=launch_setup),
    ])
