"""Send a checked Cartesian trajectory to MoveIt and verify Isaac joint feedback."""
import math
import time


def check_start(names, positions, feedback):
    measured = dict(zip(feedback.name, feedback.position))
    if len(names) != 6 or len(positions) != 6 or not all(
        name in measured and abs(measured[name] - planned) <= .01
        for name, planned in zip(names, positions)
    ):
        raise RuntimeError("Isaac joints differ from the planned start. Check the simulation.")


def run_motion(node, trajectory, start, target, call):
    import rclpy
    from action_msgs.msg import GoalStatus
    from moveit_msgs.action import ExecuteTrajectory
    from moveit_msgs.srv import GetPositionFK
    from rclpy.action import ActionClient
    from rclpy.qos import qos_profile_sensor_data
    from rclpy.wait_for_message import wait_for_message
    from sensor_msgs.msg import JointState

    def feedback():
        ok, msg = wait_for_message(JointState, node, "/isaac_joint_states",
                                   qos_profile=qos_profile_sensor_data, time_to_wait=3)
        if not ok:
            raise RuntimeError("No fresh Isaac joint feedback.")
        return msg

    path = trajectory.joint_trajectory
    client = ActionClient(node, ExecuteTrajectory, "/execute_trajectory")
    try:
        if not client.wait_for_server(timeout_sec=5):
            raise RuntimeError("MoveIt execution action unavailable.")
        before = feedback()
        if not node.count_subscribers("/isaac_joint_commands") or not node.count_publishers("/isaac_joint_commands"):
            raise RuntimeError("Isaac command bridge unavailable.")
        check_start(path.joint_names, path.points[0].positions, before)
        future = client.send_goal_async(ExecuteTrajectory.Goal(trajectory=trajectory))
        rclpy.spin_until_future_complete(node, future, timeout_sec=5)
        if not future.done():
            raise SystemExit("Unknown goal status. Check Isaac before restarting.")
        goal = future.result()
        if not goal.accepted:
            raise RuntimeError("MoveIt rejected the trajectory.")
        done = goal.get_result_async()
        rclpy.spin_until_future_complete(node, done, timeout_sec=60)
        if not done.done():
            cancel = goal.cancel_goal_async()
            rclpy.spin_until_future_complete(node, cancel, timeout_sec=3)
            raise SystemExit("Timeout. Cancellation requested. Verify Isaac is idle before restarting.")
        result = done.result()
        if result.status != GoalStatus.STATUS_SUCCEEDED or result.result.error_code.val != 1:
            raise RuntimeError(f"Motion failed (MoveIt {result.result.error_code.val}). Check Isaac.")
    finally:
        client.destroy()
    print("MoveIt reported success. Checking Isaac feedback.")
    time.sleep(.5)  # Sample after the controller has settled.
    measured = feedback()
    if rclpy.time.Time.from_msg(measured.header.stamp) <= rclpy.time.Time.from_msg(before.header.stamp):
        raise RuntimeError("Stale Isaac feedback. Position unverified.")
    check_names = set(path.joint_names)
    if not check_names.issubset(measured.name) or len(measured.position) != len(measured.name):
        raise RuntimeError("Incomplete joint feedback.")
    req = GetPositionFK.Request(fk_link_names=["grasp_tcp"])
    req.header.frame_id = "world"
    req.robot_state.is_diff = True
    req.robot_state.joint_state.name = measured.name
    req.robot_state.joint_state.position = measured.position
    fk = call(GetPositionFK, "/compute_fk", req, 5)
    if fk.error_code.val != 1 or not fk.pose_stamped:
        raise RuntimeError("Measured position unavailable.")
    p = fk.pose_stamped[0].pose.position
    actual = (p.x, p.y, p.z)
    error = math.dist(target, actual) * 1000
    print("Measured world (m)", *(f"{v:.5f}" for v in actual))
    print("Measured offset (mm)", *(f"{1000*(b-a):.3f}" for a,b in zip(start,actual)))
    print(f"Tracking error {error:.3f} mm")
    if not error <= 2:
        raise RuntimeError("Tracking error exceeds 2 mm. Inspect the scene before another move.")
