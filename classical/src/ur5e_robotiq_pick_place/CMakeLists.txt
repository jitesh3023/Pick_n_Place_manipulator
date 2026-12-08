cmake_minimum_required(VERSION 3.8)
project(ur5e_robotiq_pick_place)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "srv/PickPlace.srv"
)

install(PROGRAMS scripts/pick_place.py
  DESTINATION lib/${PROJECT_NAME}
)

install(DIRECTORY launch config
  DESTINATION share/${PROJECT_NAME}/
)

ament_package()
