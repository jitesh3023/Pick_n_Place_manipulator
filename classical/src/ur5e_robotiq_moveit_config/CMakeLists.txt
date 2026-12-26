cmake_minimum_required(VERSION 3.8)
project(ur5e_robotiq_moveit_config)

if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# find dependencies
find_package(ament_cmake REQUIRED)
find_package(moveit_ros_move_group REQUIRED)
find_package(moveit_ros_planning REQUIRED)
find_package(moveit_msgs REQUIRED)
find_package(pluginlib REQUIRED)

add_library(ur5e_locked_scene SHARED src/locked_scene_service.cpp)
target_compile_features(ur5e_locked_scene PRIVATE cxx_std_17)
ament_target_dependencies(ur5e_locked_scene moveit_ros_move_group moveit_ros_planning moveit_msgs pluginlib)
pluginlib_export_plugin_description_file(moveit_ros_move_group locked_scene_plugin.xml)
install(TARGETS ur5e_locked_scene LIBRARY DESTINATION lib)

if(BUILD_TESTING)
  find_package(ament_lint_auto REQUIRED)
  # the following line skips the linter which checks for copyrights
  # comment the line when a copyright and license is added to all source files
  set(ament_cmake_copyright_FOUND TRUE)
  # the following line skips cpplint (only works in a git repo)
  # comment the line when this package is in a git repo and when
  # a copyright and license is added to all source files
  set(ament_cmake_cpplint_FOUND TRUE)
  ament_lint_auto_find_test_dependencies()
endif()

install(DIRECTORY launch config
  DESTINATION share/${PROJECT_NAME}
)

ament_package()
