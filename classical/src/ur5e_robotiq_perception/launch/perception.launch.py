import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    config = PathJoinSubstitution([FindPackageShare("ur5e_robotiq_perception"), "config", "perception.yaml"])
    overrides = [{"model_id": os.environ["PICK_VLM"]}] if os.getenv("PICK_VLM") else []
    return LaunchDescription([
        # torch/transformers live in this venv, not in system Python
        DeclareLaunchArgument("python", default_value="/mnt/moveit/classical/.venv/bin/python"),
        DeclareLaunchArgument("use_sim_time", default_value="true"),
        Node(package="ur5e_robotiq_perception", executable="object_detector.py", name="object_detector",
             output="screen", prefix=LaunchConfiguration("python"),
             parameters=[config, *overrides, {"use_sim_time": ParameterValue(LaunchConfiguration("use_sim_time"),
                                                                 value_type=bool)}]),
    ])
