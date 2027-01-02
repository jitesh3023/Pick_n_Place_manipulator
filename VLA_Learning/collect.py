"""Run a single transfer or clear the table in Isaac Sim. Optionally record the motion."""
from contextlib import nullcontext
import math
import random
import time

import rclpy
from moveit_msgs.msg import PlanningSceneComponents as Scene
from moveit_msgs.srv import GetPlanningScene
from rclpy.qos import qos_profile_sensor_data
from rclpy.wait_for_message import wait_for_message
from std_srvs.srv import SetBool
from tf2_msgs.msg import TFMessage
from ur5e_robotiq_pick_place.srv import PickPlace

from randomize_object import OBJECTS, region_for, reset_service


class ResetRequired(SystemExit):
    """A stopped Isaac attempt that needs a fresh simulation before retrying."""


class AttemptFailed(RuntimeError):
    """A discarded attempt with no uncertain motion or attachment."""


def check_clearance(node, placed):
    """Verify every placed object together while continuing to service recording callbacks."""
    anchor = None
    last_stamp = None
    deadline = time.monotonic() + 15
    latest = []

    def receive(frame):
        latest[:] = [frame]

    sub = node.create_subscription(TFMessage, "/ground_truth/objects", receive, qos_profile_sensor_data)
    try:
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.1)
            if not latest:
                continue
            poses = {t.child_frame_id: t for t in latest.pop().transforms
                     if t.header.frame_id == "world" and t.child_frame_id in placed}
            if len(poses) != len(placed):
                continue
            stamps = {t.header.stamp.sec * 10**9 + t.header.stamp.nanosec for t in poses.values()}
            if len(stamps) != 1:
                continue
            now = stamps.pop()
            if last_stamp is not None and now <= last_stamp:
                continue
            positions = {}
            for name, t in poses.items():
                p = t.transform.translation
                positions[name] = (p.x, p.y, p.z)
                if not all(map(math.isfinite, positions[name])):
                    raise SystemExit(f"Invalid ground truth for {name}. Check Isaac.")
            # A rolling object may never settle on the floor. Confirm the fall
            # in two advancing frames after execution and the empty-hand check.
            if last_stamp is not None:
                for name, xyz in positions.items():
                    if xyz[2] < -.05 and previous[name][2] < -.05:
                        raise AttemptFailed(f"{name} fell below the table (z={xyz[2]:.3f} m).")
            last_stamp, previous = now, positions
            if anchor is None or any(math.dist(anchor[k], v) > .001 for k, v in positions.items()):
                anchor, start = positions, now
            elif now - start >= 250_000_000:
                for name, xyz in positions.items():
                    verify_in_bin(name, xyz, poses[name].transform.rotation)
                return
        raise SystemExit(f"Could not verify settled poses for {', '.join(placed)}. Check Isaac.")
    finally:
        node.destroy_subscription(sub)


def run(node, recording=None, region=None, target="red_cube"):
    pick = node.create_client(PickPlace, "/pick_place")
    clearing = target == "empty_table"
    order = random.sample(list(OBJECTS), len(OBJECTS)) if clearing else [target]
    first = order[0]
    reset = node.create_client(SetBool, reset_service(region, first))
    scene = node.create_client(GetPlanningScene, "/get_planning_scene")

    # 1. Check readiness before changing the scene.
    if not pick.wait_for_service(timeout_sec=5):
        raise SystemExit("Start the Isaac MTC task window first.")
    check_hand(node, scene)

    # 2. Set up the scene and wait for the target to settle.
    original = region == "original"
    if original and original_scene(node):
        print("Using the existing original scene.", flush=True)
    else:
        print("Restoring original scene..." if original else "Randomizing objects...", flush=True)
        call(node, reset, SetBool.Request(data=True))
    (x, y, _), _ = settled_object(node, first)
    if original and math.dist((x, y), OBJECTS[first][0][:2]) > .001:
        raise AttemptFailed("Target moved from its original position. No motion requested.")
    if region and not original and region_for(x, y) != region:
        raise AttemptFailed(f"Target settled outside {region}. No motion requested.")

    if clearing:
        with recording if recording is not None else nullcontext():
            for step, name in enumerate(order, 1):
                print(f"Clearing table {step}/{len(order)}: {name}", flush=True)
                request = PickPlace.Request(instruction=f"isaac_clear_table {name} {step}", plan_only=False)
                call(node, pick, request, timeout=750)
                check_hand(node, scene)
                check_clearance(node, order[:step])
        print("Success: all five objects settled in the green bin.")
        return

    # 3. Let MTC read the object pose and execute one transfer.
    print(f"Moving the {target} into the green bin...", flush=True)
    request = PickPlace.Request(instruction=f"isaac_ground_truth {target}", plan_only=False)
    with recording if recording is not None else nullcontext():
        call(node, pick, request, timeout=750)

    # 4. Verify the measured resting position separately from the planned release.
    check_hand(node, scene)
    verify_in_bin(target, *settled_object(node, target))
    print(f"Success: {target} verified in the green bin.")


def verify_in_bin(target, xyz, rotation):
    x, y, z = xyz
    (_, _, half_height), (hx, hy) = OBJECTS[target]
    if target == "purple_block":
        hx, hy = block_extents(rotation, hx, hy)
    if not (.39+hx <= x <= .71-hx and .26+hy <= y <= .48-hy
            and abs(z - (.010 + half_height)) <= .003):
        raise AttemptFailed(f"Failed: {target} did not settle inside the green bin.")


def call(node, client, request, timeout=10):
    """Wait for a ROS service response or stop the episode."""
    if not client.wait_for_service(timeout_sec=5):
        raise SystemExit(f"{client.srv_name} unavailable")
    scene_read = isinstance(request, GetPlanningScene.Request)
    attempts = 4 if scene_read else 1
    for attempt in range(1, attempts + 1):
        future = client.call_async(request)
        rclpy.spin_until_future_complete(node, future, timeout_sec=15 if scene_read else timeout)
        if future.done():
            break
        if scene_read:
            client.remove_pending_request(future)
        if attempt == attempts or not rclpy.ok():
            raise SystemExit(f"{client.srv_name} timed out. Check Isaac before retrying.")
        print(f"{client.srv_name} timed out. Retrying read ({attempt + 1}/{attempts}).", flush=True)
    reply = future.result()
    if hasattr(reply, "success") and not reply.success:
        if isinstance(request, PickPlace.Request):
            fields = request.instruction.split()
            clearing = fields[:1] == ["isaac_clear_table"]
            if clearing and any(reason in reply.message for reason in (
                    "GraspGenX needs an open, empty gripper.",
                    "Gripper is not open after cancellation.",
                    "Transfer recovery failed. Check Isaac before continuing.",
                    "Isaac wall guard unavailable or changed (expected PID",
                    "Wall guard lost during execution.",
                    "Isaac wall guard stopped or stale.",
            )):
                raise ResetRequired(reply.message)
            block = fields[:2] == ["isaac_ground_truth", "purple_block"]
            if (clearing or block) and reply.message.endswith(
                    "Transfer plan invalidated. Returned home with empty gripper."):
                raise AttemptFailed(reply.message)
        if isinstance(request, PickPlace.Request) and "No movement requested." in reply.message:
            raise AttemptFailed(reply.message)
        raise SystemExit(reply.message)
    return reply


def check_hand(node, scene):
    request = GetPlanningScene.Request()
    request.components.components = Scene.ROBOT_STATE | Scene.ROBOT_STATE_ATTACHED_OBJECTS
    state = call(node, scene, request).scene.robot_state
    joints = dict(zip(state.joint_state.name, state.joint_state.position))
    angle = joints.get("robotiq_85_left_knuckle_joint", math.inf)
    if not math.isfinite(angle):
        raise SystemExit("Missing or invalid gripper feedback. Check Isaac.")
    if state.attached_collision_objects or not abs(angle) < 0.02:
        raise ResetRequired("Expected an open, empty gripper. Check Isaac.")


def original_scene(node):
    """Reuse the untouched scene when all five world poses match the USD layout."""
    ok, frame = wait_for_message(TFMessage, node, "/ground_truth/objects",
                                 qos_profile=qos_profile_sensor_data, time_to_wait=3)
    if not ok:
        raise SystemExit("No fresh object poses to verify the original scene.")
    poses = {t.child_frame_id: t.transform for t in frame.transforms
             if t.header.frame_id == "world"}
    for name, (target, _) in OBJECTS.items():
        if name not in poses:
            return False
        p = poses[name].translation
        # Allow 1 mm for settling and 1 degree from the initial orientation.
        if not math.dist((p.x, p.y, p.z), target) <= .001:
            return False
        if name != "orange_ball" and not abs(poses[name].rotation.w) >= math.cos(math.radians(.5)):
            return False
    return True


def block_extents(rotation, hx, hy):
    """Project the three half-axes of the 95 x 45 x 45 mm block onto world X/Y."""
    q = (rotation.x, rotation.y, rotation.z, rotation.w)
    norm = math.hypot(*q)
    if not .99 <= norm <= 1.01:
        raise SystemExit("Invalid purple block orientation in ground truth.")
    x, y, z, w = (v / norm for v in q)
    return (
        hx * abs(1 - 2*(y*y + z*z)) + hy * (abs(2*(x*y - w*z)) + abs(2*(x*z + w*y))),
        hx * abs(2*(x*y + w*z)) + hy * (abs(1 - 2*(x*x + z*z)) + abs(2*(y*z - w*x))),
    )


def settled_object(node, target):
    """Require less than 1 mm of movement over 0.25 simulated seconds."""
    anchor = None
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        ok, frame = wait_for_message(TFMessage, node, "/ground_truth/objects",
                                     qos_profile=qos_profile_sensor_data, time_to_wait=1)
        if not ok:
            continue
        for t in frame.transforms:
            if t.child_frame_id != target or t.header.frame_id != "world":
                continue
            p = t.transform.translation
            xyz = (p.x, p.y, p.z)
            stamp = t.header.stamp.sec + t.header.stamp.nanosec * 1e-9
            if anchor is None or math.dist(anchor, xyz) > 0.001:
                anchor, start = xyz, stamp
            elif stamp - start >= 0.25:
                print(f"{target} ({p.x:.3f}, {p.y:.3f}, {p.z:.3f}) m")
                return xyz, t.transform.rotation
    raise SystemExit(f"No settled {target} in fresh ground truth.")


if __name__ == "__main__":
    rclpy.init()
    node = rclpy.create_node("collect")
    try:
        run(node)
        print("No data recorded.")
    except AttemptFailed as exc:
        raise SystemExit(str(exc)) from None
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
