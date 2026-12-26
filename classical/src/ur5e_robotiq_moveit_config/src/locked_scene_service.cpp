#include <moveit/move_group/move_group_capability.hpp>
#include <moveit/moveit_cpp/moveit_cpp.hpp>
#include <moveit/planning_scene_monitor/planning_scene_monitor.hpp>
#include <moveit_msgs/srv/get_planning_scene.hpp>
#include <pluginlib/class_list_macros.hpp>

namespace ur5e_pick
{
class LockedSceneService final : public move_group::MoveGroupCapability
{
  using Service = moveit_msgs::srv::GetPlanningScene;
  rclcpp::Service<Service>::SharedPtr service_;

public:
  LockedSceneService() : MoveGroupCapability("LockedSceneService") {}

  void initialize() override
  {
    auto monitor = context_->planning_scene_monitor_;
    service_ = context_->moveit_cpp_->getNode()->create_service<Service>(
        "get_planning_scene", [monitor](Service::Request::SharedPtr req, Service::Response::SharedPtr res) {
          const auto mask = req->components.components;
          if (!mask || (mask & moveit_msgs::msg::PlanningSceneComponents::TRANSFORMS))
            monitor->updateFrameTransforms();
          // MoveIt 2.12.4's default service locks only the scene mutex.
          // The monitor's RAII lock also protects the live occupancy tree
          // throughout serialization, including full-scene MTC requests.
          planning_scene_monitor::LockedPlanningSceneRO scene(monitor);
          if (mask)
            scene->getPlanningSceneMsg(res->scene, req->components);
          else
            scene->getPlanningSceneMsg(res->scene);
        });
  }
};
}  // namespace ur5e_pick

PLUGINLIB_EXPORT_CLASS(ur5e_pick::LockedSceneService, move_group::MoveGroupCapability)
