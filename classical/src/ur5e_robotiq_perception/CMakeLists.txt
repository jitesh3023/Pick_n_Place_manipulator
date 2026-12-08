cmake_minimum_required(VERSION 3.8)
project(ur5e_robotiq_perception)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(geometry_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "srv/DetectObject.srv"
  DEPENDENCIES geometry_msgs
)

install(PROGRAMS scripts/object_detector.py
  DESTINATION lib/${PROJECT_NAME}
)

install(DIRECTORY launch config
  DESTINATION share/${PROJECT_NAME}/
)

ament_package()
