from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import Command, FindExecutable, LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare
from launch.conditions import IfCondition

def generate_launch_description():
    sim = LaunchConfiguration('sim')
    bringup =   FindPackageShare('ur5e_robotiq_bringup')
    xacro_file = PathJoinSubstitution([bringup, "urdf", "ur5e_robotiq_control.urdf.xacro"])
    controllers = PathJoinSubstitution([bringup, "config", "controllers.yaml"])
    rviz_config = PathJoinSubstitution([FindPackageShare("ur5e_robotiq_description"), "rviz", "view_robot.rviz"])
    robot_description = ParameterValue(
        Command([FindExecutable(name="xacro"), " ", xacro_file, " sim:=", sim]),
        value_type=str)

    return LaunchDescription([DeclareLaunchArgument("sim", default_value="mock"),
                              DeclareLaunchArgument("rviz", default_value="true"),
                              Node(package="robot_state_publisher", executable="robot_state_publisher", parameters=[{"robot_description": robot_description}]), 
                              Node(package="controller_manager", executable="ros2_control_node", parameters=[controllers]),
                              Node(package="controller_manager", executable="spawner", arguments=["joint_state_broadcaster", "arm_controller", "gripper_controller"]),
                              Node(package="rviz2", executable="rviz2", arguments=["-d", rviz_config], condition=IfCondition(LaunchConfiguration("rviz"))),
    ])