"""UR5e keyboard control for the fixed overhead Isaac scene."""
import argparse
import xml.etree.ElementTree as ET
import fcntl
import io
import threading
from contextlib import contextmanager
import math
import os
from pathlib import Path
import select
import signal
import sys
import termios
import time
import tty

import rclpy
from control_msgs.action import FollowJointTrajectory
from rclpy.action import ActionClient
from rclpy.signals import SignalHandlerOptions
from trajectory_msgs.msg import JointTrajectoryPoint
from moveit_msgs.msg import Constraints, JointConstraint
from moveit_msgs.srv import GetMotionPlan, GetPositionFK, GetPositionIK, GetStateValidity
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState, CompressedImage, Image, PointCloud2
from std_srvs.srv import Empty
from moveit_msgs.srv import GetPlanningScene
from rclpy.executors import SingleThreadedExecutor

ARM = ("shoulder_pan_joint", "shoulder_lift_joint", "elbow_joint",
       "wrist_1_joint", "wrist_2_joint", "wrist_3_joint")
GRIP = "robotiq_85_left_knuckle_joint"
# Keyboard tuning. Edit the normal or fine column, then restart teleop.
# Target          decrease increase normal  fine   unit
CONTROLS = {
    "x":            ("a", "d",       20,     5,    "mm"),
    "y":            ("s", "w",       20,     5,    "mm"),
    "z":            ("f", "r",       20,     5,    "mm"),
    "yaw":          ("e", "q",        5,     2,    "deg"),
    GRIP:           ("o", "c",     0.10,  0.05,    "rad"),
    "elbow_joint":  ("i", "k",     0.10,  0.05,    "rad"),
    "wrist_2_joint": ("j", "l",    0.10,  0.05,    "rad"),
}
STEP_SECONDS = 0.6


def key_guide(controls):
    actions = {
        "x": ("Move left", "Move right"),
        "y": ("Move toward image bottom", "Move toward image top"),
        "z": ("Lower gripper", "Raise gripper"),
        "yaw": ("Rotate clockwise", "Rotate counterclockwise"),
        GRIP: ("Open fingers", "Close fingers"),
        "elbow_joint": ("Decrease elbow angle", "Increase elbow angle"),
        "wrist_2_joint": ("Decrease wrist 2 angle", "Increase wrist 2 angle"),
    }
    lines = ["Directions follow the overhead camera. Rotation is about world Z."]
    for target, (minus, plus, _, _, unit) in CONTROLS.items():
        down, up = actions[target]
        lines.append(f"{minus.upper()}  {down:<26} {plus.upper()}  {up:<26} {controls[plus][1]:g} {unit}")
    lines.append("T toggle gripper OctoMap checks | M refresh map | ? show keys")
    lines.append(f"{STEP_SECONDS:g} s per step | Space request cancel | X exit")
    return "\n".join(lines)


def keyboard_controls(fine):
    controls = {}
    for target, (minus, plus, normal, small, unit) in CONTROLS.items():
        step = small if fine else normal
        if not math.isfinite(step) or step <= 0 or (unit == "rad" and step > .15):
            raise SystemExit(f"Invalid {target} step {step} {unit}. Joint steps must be ≤ 0.15 rad.")
        for key, value in ((minus, -step), (plus, step)):
            if key in controls or len(key) != 1 or not key.isascii() or not key.islower() or key in ("x", "m", "t"):
                raise SystemExit(f"Duplicate or reserved control key {key!r}")
            controls[key] = (target, value)
    return controls


GUARD = Path("/tmp/ur5e-isaac-wall-guard")


def check_guard():
    try:
        state, pid, stamp = GUARD.read_text().split()
        age = time.monotonic() - float(stamp)
    except (OSError, ValueError):
        raise SystemExit("Isaac wall guard unavailable. Check /tmp/scene.log.")
    if state == "stopped":
        raise SystemExit("Isaac wall guard stopped. Check /tmp/scene.log and reset the scene before retrying.")
    if state != "active" or not 0 <= age < 3:
        raise SystemExit("Isaac wall guard is starting or stale. Check /tmp/scene.log.")

    return int(pid)


@contextmanager
def keyboard_contact():
    """Keep keyboard control exclusive to one session per Isaac process."""
    pid = check_guard()
    path = Path(f"/tmp/ur5e-keyboard-{pid}.lock")
    try:
        lock = path.open("r")
    except FileNotFoundError:
        raise SystemExit("Restart Isaac to load the keyboard contact rule.")
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another keyboard session is active.")
        print("Isaac allows gripper/bin contact. Arm collision checks stay active.")
        yield pid


def positions(msg):
    values = dict(zip(msg.name, msg.position))
    if (len(msg.name) != len(msg.position) or len(values) != len(msg.name)
            or any(not math.isfinite(values.get(j, math.nan)) for j in (*ARM, GRIP))):
        raise ValueError("Missing or invalid joint feedback")
    return values


FINGER_LINKS = {f"robotiq_85_{side}_{part}_link"
                for side in ("left", "right")
                for part in ("finger_tip", "finger", "inner_knuckle")}


def gripper_contacts_only(contacts, objects, *, allow_voxels):
    """Restrict manual contact to the hand, never the UR arm or table."""
    if not contacts:
        return False
    for c in contacts:
        if (c.body_type_1, c.body_type_2) == (c.WORLD_OBJECT, c.ROBOT_LINK):
            world, link = c.contact_body_1, c.contact_body_2
        elif (c.body_type_2, c.body_type_1) == (c.WORLD_OBJECT, c.ROBOT_LINK):
            world, link = c.contact_body_2, c.contact_body_1
        else:
            return False
        if not link.startswith("robotiq_85_"):
            return False
        if world == "<octomap>":
            # Keep the table plane and its 1 cm voxel layer protected.
            if not allow_voxels or c.header.frame_id != "world" or not c.position.z > .01:
                return False
        elif world not in objects:
            return False
    return True


def grasp_contacts_only(contacts, center):
    """Accept only reported finger contacts near the grasp in this Isaac scene."""
    if center is None or not contacts:
        return False
    for contact in contacts:
        bodies = {contact.contact_body_1, contact.contact_body_2}
        if (contact.header.frame_id != "world" or "<octomap>" not in bodies
                or not bodies.intersection(FINGER_LINKS)):
            return False
        p = contact.position
        if not (math.hypot(p.x-center.x, p.y-center.y) <= .05
                and abs(p.z-center.z) <= .05 and p.z > .012):
            return False
        # Exclude the bin floor and walls with a voxel margin.
        if .37 <= p.x <= .73 and .24 <= p.y <= .50 and p.z <= .105:
            if not (.40 < p.x < .70 and .27 < p.y < .47 and p.z > .022):
                return False
    return True


def offset(pose, target, change):
    if target != "yaw":
        p = pose.position
        setattr(p, target, getattr(p, target) + change / 1000)
        return
    # Pre-multiply by a world Z rotation, preserving the actual tool tilt.
    half = math.radians(change) / 2
    s, c = math.sin(half), math.cos(half)
    q = pose.orientation
    q.x, q.y = c*q.x-s*q.y, s*q.x+c*q.y
    q.z, q.w = c*q.z+s*q.w, c*q.w-s*q.z


@contextmanager
def camera_feeds():
    # Share one encoder between the optional camera window and keyboard session.
    with open(f"/tmp/teleop-cameras-{os.getuid()}-{rclpy.get_default_context().get_domain_id()}.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Using existing compressed camera feeds.")
            yield False
            return
        with encode_feeds():
            print("Foxglove topics /camera/rgb/compressed and /wrist_camera/rgb/compressed")
            yield True


@contextmanager
def encode_feeds():
    """Keep a single latest frame per view while the terminal waits for a key."""
    from PIL import Image as PILImage
    node = rclpy.create_node("teleop_cameras")
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    last = {}

    def encode(msg, pub):
        now = time.monotonic()
        if not pub.get_subscription_count() or now - last.get(pub, 0) < .05:
            return
        last[pub] = now
        if msg.encoding != "rgb8":
            node.get_logger().warning("Expected rgb8 camera input", once=True)
            return
        image = PILImage.frombytes("RGB", (msg.width, msg.height), bytes(msg.data),
                                   "raw", "RGB", msg.step)
        frame = io.BytesIO()
        image.save(frame, "JPEG", quality=80)
        pub.publish(CompressedImage(header=msg.header, format="jpeg", data=frame.getvalue()))

    for topic in ("/camera/rgb", "/wrist_camera/rgb"):
        pub = node.create_publisher(CompressedImage, topic + "/compressed", 1)
        node.create_subscription(Image, topic, lambda msg, out=pub: encode(msg, out), qos)
    worker = threading.Thread(target=executor.spin, daemon=True)
    worker.start()
    try:
        yield
    finally:
        executor.shutdown()
        worker.join()
        node.destroy_node()


class Teleop:
    def __init__(self, node):
        self.check_octomap = False
        self.scene_client = node.create_client(GetPlanningScene, "/get_planning_scene")
        self.node = node
        self.latest = self.command = None
        self.clients = {
            joints: ActionClient(node, FollowJointTrajectory,
                                  f"/{name}_controller/follow_joint_trajectory")
            for name, joints in (("arm", ARM), ("gripper", (GRIP,)))
        }
        node.create_subscription(JointState, "/isaac_joint_commands", self.reference, 1)
        node.create_subscription(JointState, "/isaac_joint_states", self.receive,
                                 QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        self.fk = node.create_client(GetPositionFK, "/compute_fk")
        self.ik = node.create_client(GetPositionIK, "/compute_ik")
        self.valid = node.create_client(GetStateValidity, "/check_state_validity")

    def reference(self, msg):
        self.command = msg

    def receive(self, msg):
        if self.latest is None or msg.header.stamp != self.latest.header.stamp:
            self.updated = time.monotonic()
        self.latest = msg

    def feedback(self):
        check_guard()
        self.latest = self.command = None
        deadline = time.monotonic()+4
        first = None
        while time.monotonic() < deadline:
            rclpy.spin_once(self.node, timeout_sec=.2)
            if self.latest is None:
                continue
            ts = self.latest.header.stamp
            stamp = ts.sec*10**9 + ts.nanosec
            if first is None:
                first = stamp
            elif stamp > first and self.command is not None:
                return self.latest
        check_guard()
        if self.command is None and self.latest is not None:
            raise RuntimeError("Missing /isaac_joint_commands. Check the motion window.")
        raise RuntimeError("No advancing /isaac_joint_states. Check Isaac playback.")

    def call(self, client, request, timeout=4):
        if not client.wait_for_service(timeout_sec=3):
            raise RuntimeError(f"{client.srv_name} unavailable")
        future = client.call_async(request)
        rclpy.spin_until_future_complete(self.node, future, timeout_sec=timeout)
        if not future.done():
            future.cancel()
            raise RuntimeError(f"{client.srv_name} timed out")
        return future.result()

    def tool(self, state):
        req = GetPositionFK.Request(fk_link_names=["grasp_tcp"])
        req.header.frame_id = "world"
        req.robot_state = state
        fk = self.call(self.fk, req)
        if fk.error_code.val != 1 or not fk.pose_stamped:
            raise RuntimeError("Cannot determine tool pose")
        return fk.pose_stamped[0]

    def home(self):
        srdf = (Path(__file__).resolve().parents[1] / "classical/src" /
                "ur5e_robotiq_moveit_config/config/ur5e_robotiq.srdf")
        group = ET.parse(srdf).find("group_state[@group='ur_manipulator'][@name='home']")
        if group is None:
            raise RuntimeError("Missing UR5e home pose")
        goal = {j.get("name"): float(j.get("value")) for j in group.findall("joint")}
        if set(goal) != set(ARM) or not all(map(math.isfinite, goal.values())):
            raise RuntimeError("Invalid UR5e home pose")

        def at_home(state):
            return all(abs(state[j] - goal[j]) < .02 for j in ARM)

        msg = self.feedback()
        current = positions(msg)
        if at_home(current):
            print("Arm already home.")
            return
        if not any(n.node_name == "ur5e_robotiq_system" for n in
                   self.node.get_publishers_info_by_topic("/isaac_joint_commands")):
            raise RuntimeError("Isaac controller bridge missing")
        print("Planning arm motion to home. Space cancels.", flush=True)
        client = self.node.create_client(GetMotionPlan, "/plan_kinematic_path")
        req = GetMotionPlan.Request()
        plan = req.motion_plan_request
        plan.group_name = "ur_manipulator"
        plan.start_state.is_diff = True
        plan.start_state.joint_state = msg
        plan.num_planning_attempts = 3
        plan.allowed_planning_time = 5.
        plan.max_velocity_scaling_factor = .2
        plan.max_acceleration_scaling_factor = .2
        # From the nearly straight reset pose, lift clear of the bin rim
        # before folding the elbow. Validate both legs before dispatch.
        targets = [goal]
        if all(abs(current[j]) < .05 for j in ARM):
            targets.insert(0, dict(current, shoulder_lift_joint=-.25))
        combined = None
        for target in targets:
            plan.goal_constraints = [Constraints(joint_constraints=[
                JointConstraint(joint_name=j, position=target[j], weight=1.,
                                tolerance_above=.001, tolerance_below=.001) for j in ARM])]
            result = self.call(client, req, timeout=10).motion_plan_response
            path = result.trajectory.joint_trajectory
            if result.error_code.val != 1 or not path.points or set(path.joint_names) != set(ARM):
                raise RuntimeError(f"Home planning failed (MoveIt {result.error_code.val})")
            if result.trajectory_start.attached_collision_objects:
                raise RuntimeError("Cannot home with a MoveIt attachment")
            end = dict(zip(path.joint_names, path.points[-1].positions))
            if any(abs(end[j]-target[j]) > .02 for j in ARM):
                raise RuntimeError("Unexpected home waypoint")
            if combined is None:
                combined = path
            else:
                if path.joint_names != combined.joint_names:
                    raise RuntimeError("Inconsistent home trajectory joints")
                stop = combined.points[-1].time_from_start
                for point in path.points[1:]:
                    dt = point.time_from_start
                    carry, dt.nanosec = divmod(dt.nanosec + stop.nanosec, 10**9)
                    dt.sec += stop.sec + carry
                    combined.points.append(point)
            plan.start_state.joint_state = JointState(
                name=[*ARM, GRIP], position=[*(end[j] for j in ARM), current[GRIP]])
        fresh = positions(self.feedback())
        if any(abs(fresh[j]-current[j]) > .003 for j in (*ARM, GRIP)):
            raise RuntimeError("Robot changed during home planning")
        if interrupted():
            raise SystemExit("Homing cancelled before dispatch.")
        check_guard()
        print("Moving arm home. Space cancels.", flush=True)
        if not self.send(self.clients[ARM], FollowJointTrajectory.Goal(trajectory=combined)):
            raise SystemExit("Homing cancelled.")
        if not at_home(positions(self.feedback())):
            raise RuntimeError("Home position not reached. Check Isaac.")
        print("Home verified.")

    def refresh_map(self):
        """Rebuild MoveIt's shared map while stationary. Never replay a rejected key."""
        self.feedback()
        print("Refreshing OctoMap. Waiting for fresh depth...", flush=True)
        clear = self.node.create_client(Empty, "/clear_octomap")
        scene = self.node.create_client(GetPlanningScene, "/get_planning_scene")
        clouds = []
        sub = self.node.create_subscription(
            PointCloud2, "/camera/depth_pcl_filtered",
            lambda msg: clouds.append(msg.header.stamp) if msg.data else None,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
        try:
            self.call(clear, Empty.Request())
            start = self.feedback().header.stamp
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                check_guard()
                rclpy.spin_once(self.node, timeout_sec=.1)
                if not clouds:
                    continue
                stamp = clouds[-1]
                clouds.clear()
                if (stamp.sec, stamp.nanosec) <= (start.sec, start.nanosec):
                    continue
                req = GetPlanningScene.Request()
                req.components.components = req.components.OCTOMAP
                if self.call(scene, req).scene.world.octomap.octomap.data:
                    print("Map refreshed. Check the camera before the next step.")
                    return
            raise SystemExit("Fresh depth or OctoMap unavailable. Teleop stopped.")
        finally:
            self.node.destroy_subscription(sub)
            self.node.destroy_client(scene)
            self.node.destroy_client(clear)

    def step(self, target, change):
        msg = self.feedback()
        current = positions(msg)
        check = GetStateValidity.Request()
        check.robot_state.is_diff = True
        check.robot_state.joint_state = msg
        reference = positions(self.command)
        # A part between the jaws can prevent tracking the requested closure.
        # This is a contact hint, not verification that a grasp succeeded.
        gap = reference[GRIP] - current[GRIP]
        loaded = current[GRIP] > .02 and .01 <= gap <= .15
        contact_center = None
        if target in (*ARM, GRIP):
            joints = (GRIP,) if target == GRIP else ARM
            desired = current.copy()
            desired[target] += change
            if target == GRIP:
                if change > 0 and gap > .02:
                    print("Closure is resisted. Check the wrist camera. O opens the fingers.")
                    return
                if self.check_octomap:
                    contact_center = self.tool(check.robot_state).pose.position
                desired[target] = min(.7, max(0., desired[target]))
                if abs(desired[target] - current[target]) < .001:
                    print("Gripper already at requested limit.")
                    return
        else:
            goal = self.tool(check.robot_state)
            # Keep the exception local to the initial grasp during short
            # translations. Validate every sample including the endpoint.
            if self.check_octomap and loaded and target in ("x", "y", "z") and abs(change) <= 20:
                p = goal.pose.position
                contact_center = type(p)(x=p.x, y=p.y, z=p.z)
            elif self.check_octomap and target == "z" and change > 0 and current[GRIP] > .02:
                start = self.call(self.valid, check)
                p = goal.pose.position
                if grasp_contacts_only(start.contacts, p):
                    contact_center = type(p)(x=p.x, y=p.y, z=p.z)
            offset(goal.pose, target, change)
            request = GetPositionIK.Request()
            ik = request.ik_request
            ik.group_name, ik.ik_link_name = "ur_manipulator", "grasp_tcp"
            ik.robot_state, ik.pose_stamped = check.robot_state, goal
            ik.timeout.nanosec = 200000000
            # IK cannot exclude voxels alone. Screen every sample below.
            ik.avoid_collisions = self.check_octomap and contact_center is None
            result = self.call(self.ik, request)
            if result.error_code.val != 1:
                raise ValueError(f"No IK solution for this step (code {result.error_code.val})")
            joints = ARM
            desired = positions(result.solution.joint_state)

        delta = {j: desired[j] - current[j] for j in joints}
        if max(map(abs, delta.values())) > .15:
            joint = max(delta, key=lambda j: abs(delta[j]))
            raise ValueError(f"{joint} would change by {delta[joint]:+.3f} rad (limit 0.15)")
        # Preserve the small steady tracking offset under gravity on the arm.
        command = {j: reference[j] + delta[j] if joints == ARM else desired[j]
                   for j in joints}
        # A grasped object can hold the fingers short of the commanded angle.
        # Permit release from that measured angle, without squeezing further.
        releasing = target == GRIP and change < 0 and reference[GRIP] > current[GRIP]
        if not releasing and any(abs(reference[j]-current[j]) > .02 for j in joints):
            joint = max(joints, key=lambda j: abs(reference[j]-current[j]))
            raise ValueError(f"{joint} tracking error {reference[joint]-current[joint]:+.3f} rad")
        names = [*ARM, GRIP]
        samples = set()
        for end in (desired, command):
            distance = max(abs(end[j]-current[j]) for j in joints)
            count = max(1, math.ceil(distance/.01))
            for i in range(count+1):
                sample = [current[j] + (end[j]-current[j])*i/count
                          if j in joints else current[j] for j in names]
                samples.add(tuple(sample))
            if joints == (GRIP,):
                break

        # Send independent samples together, still requiring every reply.
        if not self.valid.wait_for_service(timeout_sec=2):
            raise RuntimeError("MoveIt validation unavailable")
        objects = {"green_bin", "green_bin_please"}
        queried_objects = False
        samples = list(samples)
        deadline = time.monotonic() + 4
        for start in range(0, len(samples), 4):
            pending = []
            try:
                for sample in samples[start:start+4]:
                    req = GetStateValidity.Request()
                    req.robot_state.is_diff = True
                    req.robot_state.joint_state = JointState(name=names, position=list(sample))
                    pending.append(self.valid.call_async(req))
                for future in pending:
                    while not future.done():
                        if time.monotonic() >= deadline:
                            raise RuntimeError("MoveIt path validation timed out")
                        rclpy.spin_once(self.node, timeout_sec=.05)
                    state = future.result()
                    if state.valid:
                        continue
                    if not queried_objects and any(
                            "<octomap>" not in (c.contact_body_1, c.contact_body_2)
                            for c in state.contacts):
                        query = GetPlanningScene.Request()
                        query.components.components = query.components.WORLD_OBJECT_GEOMETRY
                        scene = self.call(self.scene_client, query).scene
                        objects.update(o.id for o in scene.world.collision_objects
                                       if o.type.db == "ur5e_detector" and o.id not in
                                       ("table", "floor", "workbench", "tabletop", "preview_table"))
                        queried_objects = True
                    if gripper_contacts_only(state.contacts, objects, allow_voxels=not self.check_octomap):
                        continue
                    if not grasp_contacts_only(state.contacts, contact_center):
                        pairs = {f"{c.contact_body_1} / {c.contact_body_2}" for c in state.contacts}
                        raise ValueError("MoveIt rejected path. " + (", ".join(sorted(pairs)) or "No contact details"))
            finally:
                for future in pending:
                    if not future.done():
                        future.cancel()

        client = self.clients[joints]
        if not client.wait_for_server(timeout_sec=2):
            raise RuntimeError("Trajectory controller unavailable")
        fresh = positions(self.feedback())
        if any(abs(current[j]-fresh[j]) > .003 for j in names) or any(
                abs(positions(self.command)[j]-reference[j]) > .003 for j in joints):
            raise ValueError("Robot changed during checks")
        if not any(n.node_name == "ur5e_robotiq_system" for n in
                   self.node.get_publishers_info_by_topic("/isaac_joint_commands")):
            raise RuntimeError("Isaac controller bridge missing")
        if interrupted():
            print("Step discarded.")
            return
        action = FollowJointTrajectory.Goal()
        action.trajectory.joint_names = list(joints)
        point = JointTrajectoryPoint(positions=[command[j] for j in joints],
                                     velocities=[0.]*len(joints))
        point.time_from_start.sec, point.time_from_start.nanosec = divmod(round(STEP_SECONDS * 1e9), 10**9)
        action.trajectory.points = [point]
        check_guard()
        if self.send(client, action):
            positions(self.feedback())

    def send(self, client, action):
        # Defer Ctrl+C until we have a handle to cancel.
        stop = []
        previous = signal.signal(signal.SIGINT, lambda *_: stop.append(True))
        try:
            pending = client.send_goal_async(action)
            rclpy.spin_until_future_complete(self.node, pending, timeout_sec=3)
        finally:
            signal.signal(signal.SIGINT, previous)
        if not pending.done():
            raise SystemExit("Goal acceptance unknown. Check Isaac before restarting.")
        handle = pending.result()
        if not handle.accepted:
            raise RuntimeError("Controller rejected step")
        result = handle.get_result_async()
        duration = action.trajectory.points[-1].time_from_start
        deadline = time.monotonic() + max(20., 5 * (duration.sec + duration.nanosec / 1e9))
        try:
            if stop:
                raise KeyboardInterrupt
            while not result.done():
                rclpy.spin_once(self.node, timeout_sec=.03)
                check_guard()
                now = time.monotonic()
                if interrupted():
                    print("Requesting cancellation.")
                    return False
                if now > deadline or now-self.updated > 1:
                    raise SystemExit("Motion or joint feedback timed out. Check Isaac.")
        finally:
            if not result.done():
                handle.cancel_goal_async()
                rclpy.spin_until_future_complete(self.node, result, timeout_sec=3)
                if not result.done():
                    raise SystemExit("Cancellation unconfirmed. Check Isaac.")
                if result.result().status not in (4, 5):
                    raise SystemExit("Unexpected controller result. Check Isaac.")
                print("Step cancelled." if result.result().status == 5 else "Step already finished.")
        reply = result.result()
        if reply.status != 4 or reply.result.error_code != 0:
            raise SystemExit(f"Controller stopped. Check Isaac. {reply.result.error_string}")
        return True


def interrupted():
    # Discard repeats while busy. Never queue movement keys.
    while select.select([0], [], [], 0)[0]:
        key = os.read(0, 1)
        if key in (b"", b"x", b"X", b"\x04"):
            raise SystemExit("Exiting")
        if key == b" ":
            return True
    return False


def main():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=key_guide(keyboard_controls(False)))
    parser.add_argument("--resume", action="store_true", help="Keep the current Isaac pose and skip startup homing.")
    parser.add_argument("--fine", action="store_true", help="Use the smaller steps in CONTROLS.")
    parser.add_argument("--cameras-only", action="store_true", help="Publish JPEG views without keyboard control")
    args = parser.parse_args()
    if args.cameras_only:
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        try:
            with camera_feeds() as owner:
                while owner and rclpy.ok():
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            rclpy.try_shutdown()
        return
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal for Isaac teleoperation.")
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("ur5e_teleop")
    saved = termios.tcgetattr(0)
    try:
        check_guard()
        robot = Teleop(node)
        controls = keyboard_controls(args.fine)
        if not math.isfinite(STEP_SECONDS) or STEP_SECONDS <= 0:
            raise SystemExit("STEP_SECONDS must be positive.")
        tty.setcbreak(0)
        print("Live Isaac Sim control. Tap one key at a time.")
        print(key_guide(controls))
        with camera_feeds():
            print("Connecting to Isaac and MoveIt...", flush=True)
            for service in (robot.fk, robot.ik, robot.valid):
                if not service.wait_for_service(timeout_sec=5):
                    raise SystemExit(f"{service.srv_name} unavailable. Check motion window.")
            for client in robot.clients.values():
                if not client.wait_for_server(timeout_sec=5):
                    raise SystemExit("Trajectory controller unavailable. Check motion window.")
            try:
                if args.resume:
                    positions(robot.feedback())
                    print("Resuming at the measured pose.")
                else:
                    robot.home()
            except (ValueError, RuntimeError, OSError, ET.ParseError) as exc:
                raise SystemExit(str(exc)) from exc
            with keyboard_contact() as pid:
                termios.tcflush(0, termios.TCIFLUSH)
                while rclpy.ok():
                    prompt = "Ready | Gripper OctoMap " + ("ON" if robot.check_octomap else "OFF")
                    print(prompt, end="", flush=True)
                    try:
                        raw = os.read(0, 1)
                    finally:
                        print("\r" + " " * len(prompt) + "\r", end="", flush=True)
                    if raw in (b"", b"x", b"X", b"\x04"):
                        break
                    if raw == b"\x1b":
                        time.sleep(.05)
                        termios.tcflush(0, termios.TCIFLUSH)
                        continue
                    key = raw.decode("ascii", errors="ignore").lower()
                    if key == "?":
                        print(key_guide(controls))
                    elif key == "t":
                        if check_guard() != pid:
                            raise SystemExit("Isaac restarted. Reopen teleop.")
                        robot.check_octomap = not robot.check_octomap
                        termios.tcflush(0, termios.TCIFLUSH)
                    elif key == "m":
                        try:
                            if check_guard() != pid:
                                raise SystemExit("Isaac restarted. Reopen teleop.")
                            robot.refresh_map()
                        except RuntimeError as exc:
                            raise SystemExit(f"Map refresh failed. {exc}") from exc
                        termios.tcflush(0, termios.TCIFLUSH)
                    elif key in controls:
                        try:
                            if check_guard() != pid:
                                raise SystemExit("Isaac restarted. Reopen teleop.")
                            robot.step(*controls[key])
                        except (ValueError, RuntimeError) as exc:
                            print("Step rejected", exc)
                        termios.tcflush(0, termios.TCIFLUSH)
    except KeyboardInterrupt:
        print("Session interrupted. Check Isaac.")
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, saved)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
