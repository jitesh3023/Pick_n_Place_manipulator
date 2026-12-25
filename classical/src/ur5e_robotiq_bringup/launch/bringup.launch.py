import json
from pathlib import Path
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import Command, FindExecutable, LaunchConfiguration, PathJoinSubstitution, PythonExpression
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare
from launch.conditions import IfCondition

def generate_launch_description():
    mount = json.loads((Path(__file__).resolve().parents[1] / "config/wrist_camera.json").read_text())
    x, y, z = map(str, mount["xyz_m"])
    sim = LaunchConfiguration('sim')
    use_sim_time = LaunchConfiguration('use_sim_time')
    bringup =   FindPackageShare('ur5e_robotiq_bringup')
    xacro_file = PathJoinSubstitution([bringup, "urdf", "ur5e_robotiq_control.urdf.xacro"])
    controllers = PathJoinSubstitution([bringup, "config", "controllers.yaml"])
    rviz_config = PathJoinSubstitution([FindPackageShare("ur5e_robotiq_description"), "rviz", "view_robot.rviz"])
    robot_description = ParameterValue(
        Command([FindExecutable(name="xacro"), " ", xacro_file, " sim:=", sim]),
        value_type=str)
    sim_time = {"use_sim_time": ParameterValue(use_sim_time, value_type=bool)}

    return LaunchDescription([DeclareLaunchArgument("sim", default_value="mock", choices=["mock", "isaac"]),
                              DeclareLaunchArgument("rviz", default_value="true"),
                              # Isaac publishes /clock, so follow simulation time there; mock uses wall time
                              DeclareLaunchArgument("use_sim_time",
                                                    default_value=PythonExpression(["'", sim, "' == 'isaac'"])),
                              Node(package="robot_state_publisher", executable="robot_state_publisher", parameters=[{"robot_description": robot_description}, sim_time]),
                              Node(package="tf2_ros", executable="static_transform_publisher", name="scene_camera_tf", arguments=["--x", "0.5", "--y", "0.0", "--z", "1.5", "--roll", "3.14159", "--pitch", "0", "--yaw", "0", "--frame-id", "world", "--child-frame-id", "scene_camera_optical"],),
                              Node(package="tf2_ros", executable="static_transform_publisher",
                                   name="wrist_camera_tf", parameters=[sim_time],
                                   condition=IfCondition(PythonExpression(["'", sim, "' == 'isaac'"])),
                                   arguments=["--x", x, "--y", y, "--z", z,
                                              "--roll", str(mount["roll_rad"]), "--pitch", "0", "--yaw", "0",
                                              "--frame-id", "tool0", "--child-frame-id", mount["frame"]]),
                              Node(package="controller_manager", executable="ros2_control_node", parameters=[controllers, sim_time]),
                              # With sim time, activation waits for Isaac's /clock, so allow time to press Play
                              Node(package="controller_manager", executable="spawner",
                                   arguments=["joint_state_broadcaster", "arm_controller", "gripper_controller",
                                              "--switch-timeout", "30"]),
                              Node(package="rviz2", executable="rviz2", arguments=["-d", rviz_config], parameters=[sim_time], condition=IfCondition(LaunchConfiguration("rviz"))),
    ])
