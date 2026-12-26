"""Cartesian planning and optional Isaac Sim execution. Standalone CLI only previews."""
import argparse
import fcntl
import math
import re
import time

MAX_MOVE_MM = 400
AXES = {"right": (1, 0), "left": (-1, 0), "up": (0, -1), "down": (0, 1)}
CAMERA = "scene_camera_optical"
TCP = "grasp_tcp"
PICK = "pick the red cube and place it in the green bin"


def parse(prompt):
    text = " ".join(prompt.lower().replace("’", "'").split()).rstrip(".")
    if text == PICK:
        return ("pick", text)
    match = re.fullmatch(
        r"(?:go|move)(?: the gripper)?(?: (\d+(?:\.\d+)?) (cm|mm|m))?"
        r"(?: to the)?( camera's)? (right|left|up|down)( in camera view)?", text)
    if not match:
        raise ValueError("Unsupported preview. Try: move the gripper 10 cm to the camera's right")
    amount, unit, camera, direction, view = match.groups()
    if not amount:
        raise ValueError("How far?" + ("" if camera or view else " Relative to which frame?"))
    if not (camera or view):
        raise ValueError("Relative to which frame? Add 'in camera view' for camera directions.")
    distance = float(amount) * {"cm": .01, "mm": .001, "m": 1.0}[unit]
    if not .001 <= distance <= MAX_MOVE_MM / 1000:
        raise ValueError(f"Move distance must be between 1 and {MAX_MOVE_MM} mm.")
    return direction, distance


def displacement(direction, distance, q):
    # First two columns of the optical-to-world rotation. Translation cancels.
    x, y, z, w = q.x, q.y, q.z, q.w
    a, b = AXES[direction]
    return tuple(distance * (a*u + b*v) for u, v in (
        (1-2*(y*y+z*z), 2*(x*y-z*w)),
        (2*(x*y+z*w), 1-2*(x*x+z*z)),
        (2*(x*z-y*w), 2*(y*z+x*w))))


def preview(node, action, value, *, execute=False):
    import rclpy
    from geometry_msgs.msg import Pose
    from moveit_msgs.srv import GetCartesianPath, GetPositionFK
    from tf2_ros import Buffer, TransformListener

    def call(service, name, request, timeout):
        client = node.create_client(service, name)
        if not client.wait_for_service(timeout_sec=5):
            raise RuntimeError(f"{name} unavailable")
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=timeout)
        if not future.done():
            raise RuntimeError(f"{name} timed out. Check the service before retrying.")
        return future.result()

    if action == "pick":
        if execute:
            raise ValueError("Pick is preview-only. Type preview first.")
        from ur5e_robotiq_pick_place.srv import PickPlace
        result = call(PickPlace, "/pick_place",
                      PickPlace.Request(instruction=value, plan_only=True), 180)
        if not result.success:
            raise RuntimeError(result.message)
        print(result.message)
        return

    buf = Buffer()
    listener = TransformListener(buf, node)
    deadline = time.monotonic() + 8
    latest = rclpy.time.Time()
    while not all(buf.can_transform("world", frame, latest) for frame in (CAMERA, TCP)):
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Waiting for world transforms for {TCP} and {CAMERA} timed out")
        rclpy.spin_once(node, timeout_sec=.1)
    tcp = buf.lookup_transform("world", TCP, latest).transform
    camera = buf.lookup_transform("world", CAMERA, latest).transform
    delta = displacement(action, value, camera.rotation)
    target = Pose(orientation=tcp.rotation)
    start = (tcp.translation.x, tcp.translation.y, tcp.translation.z)
    end = tuple(a+b for a,b in zip(start, delta))
    target.position.x, target.position.y, target.position.z = end
    for label, xyz in (("Start", start), ("Offset", delta), ("Target", end)):
        print(label, "world (m)", *(f"{v:.5f}" for v in xyz))
    req = GetCartesianPath.Request(group_name="ur_manipulator", link_name=TCP,
        waypoints=[target], max_step=.005, avoid_collisions=True,
        max_velocity_scaling_factor=.1, max_acceleration_scaling_factor=.1)
    req.header.frame_id = "world"
    req.start_state.is_diff = True
    result = call(GetCartesianPath, "/compute_cartesian_path", req, 15)
    path = result.solution.joint_trajectory
    if result.error_code.val != 1 or not result.fraction >= .999999 or not path.points:
        if result.fraction == 0:
            from moveit_msgs.srv import GetStateValidity
            request = GetStateValidity.Request(group_name=req.group_name)
            request.robot_state.is_diff = True
            status = call(GetStateValidity, "/check_state_validity", request, 5)
            if not status.valid:
                pairs = sorted({f"{c.contact_body_1} / {c.contact_body_2}" for c in status.contacts})
                detail = ", ".join(pairs) or "check joint bounds and scene"
                raise RuntimeError(f"Invalid starting pose ({detail}). No motion requested.")
        raise RuntimeError(f"Incomplete path ({result.fraction:.1%}), MoveIt code {result.error_code.val}")
    fk = GetPositionFK.Request(fk_link_names=[TCP])
    fk.header.frame_id = "world"
    fk.robot_state.is_diff = True
    fk.robot_state.joint_state.name = path.joint_names
    fk.robot_state.joint_state.position = path.points[-1].positions
    check = call(GetPositionFK, "/compute_fk", fk, 5)
    if check.error_code.val != 1 or not check.pose_stamped:
        raise RuntimeError("Could not verify the final gripper position.")
    point = check.pose_stamped[0].pose.position
    error = math.dist(end, (point.x, point.y, point.z))
    if not error <= .002:
        raise RuntimeError(f"Endpoint error {error*1000:.2f} mm exceeds 2 mm.")
    print(f"Endpoint error {error*1000:.3f} mm")
    if execute:
        from motion import run_motion
        run_motion(node, result.solution, start, end, call)
        return
    print(f"Preview only. Complete path, {len(path.points)} points. No motion requested.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt")
    try:
        command = parse(parser.parse_args().prompt)
        import rclpy
        with open("/tmp/ur5e-pick-cli.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rclpy.init(args=[])
            node = rclpy.create_node("vlm_preview")
            try:
                preview(node, *command)
            finally:
                node.destroy_node()
                rclpy.shutdown()
    except BlockingIOError:
        raise SystemExit("Another task is running.")
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc))
