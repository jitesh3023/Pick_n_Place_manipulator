"""Run one red-cube transfer in Isaac Sim. Optionally record the motion."""
from contextlib import nullcontext
import math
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


class AttemptFailed(RuntimeError):
    """Only retry when no motion started or a completed transfer missed the bin."""


def run(node, recording=None, region=None, target="red_cube"):
    pick = node.create_client(PickPlace, "/pick_place")
    reset = node.create_client(SetBool, reset_service(region, target))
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
    x, y, _ = settled_object(node, target)
    if original and math.dist((x, y), OBJECTS[target][0][:2]) > .001:
        raise AttemptFailed("Target moved from its original position. No motion requested.")
    if region and not original and region_for(x, y) != region:
        raise AttemptFailed(f"Target settled outside {region}. No motion requested.")

    # 3. Let MTC read the object pose and execute one transfer.
    print(f"Moving the {target} into the green bin...", flush=True)
    request = PickPlace.Request(instruction=f"isaac_ground_truth {target}", plan_only=False)
    with recording if recording is not None else nullcontext():
        call(node, pick, request, timeout=750)

    # 4. Verify the measured resting position separately from the planned release.
    check_hand(node, scene)
    x, y, z = settled_object(node, target)
    (_, _, half_height), (hx, hy) = OBJECTS[target]
    if target == "purple_block":
        hx = hy = math.hypot(hx, hy)  # conservative for arbitrary landing yaw
    if not (.39+hx <= x <= .71-hx and .26+hy <= y <= .48-hy
            and abs(z - (.010 + half_height)) <= .003):
        raise AttemptFailed(f"Failed: {target} did not settle inside the green bin.")
    print(f"Success: {target} verified in the green bin.")


def call(node, client, request, timeout=10):
    """Wait for a ROS service response or stop the episode."""
    if not client.wait_for_service(timeout_sec=5):
        raise SystemExit(f"{client.srv_name} unavailable")
    future = client.call_async(request)
    rclpy.spin_until_future_complete(node, future, timeout_sec=timeout)
    if not future.done():
        raise SystemExit(f"{client.srv_name} timed out. Check Isaac before retrying.")
    reply = future.result()
    if hasattr(reply, "success") and not reply.success:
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
    if state.attached_collision_objects or not abs(angle) < 0.02:
        raise SystemExit("Expected an open, empty gripper. Check Isaac.")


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
                return xyz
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
