"""UR5e keyboard control for the fixed overhead Isaac scene."""
import argparse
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
from moveit_msgs.srv import GetPositionFK, GetPositionIK, GetStateValidity
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState, CompressedImage, Image
from rclpy.executors import SingleThreadedExecutor

ARM = ("shoulder_pan_joint", "shoulder_lift_joint", "elbow_joint",
       "wrist_1_joint", "wrist_2_joint", "wrist_3_joint")
GRIP = "robotiq_85_left_knuckle_joint"
AXES = {"w": ("y", 1), "s": ("y", -1), "a": ("x", -1), "d": ("x", 1),
        "r": ("z", 1), "f": ("z", -1)}
JOG = {"i": (ARM[2], -.05), "k": (ARM[2], .05),
       "j": (ARM[4], -.05), "l": (ARM[4], .05)}
HELP = "I/K elbow | J/L wrist 2 | W/S and A/D table | R/F height | Q/E yaw | O/C fingers | Space cancel | X exit"


GUARD = Path("/tmp/ur5e-isaac-wall-guard")


def check_guard():
    try:
        state, _, stamp = GUARD.read_text().split()
        age = time.monotonic() - float(stamp)
    except (OSError, ValueError):
        raise SystemExit("Isaac wall guard unavailable. Check /tmp/scene.log.")
    if state == "stopped":
        raise SystemExit("Isaac wall guard stopped. Check /tmp/scene.log and reset the scene before retrying.")
    if state != "active" or not 0 <= age < 3:
        raise SystemExit("Isaac wall guard is starting or stale. Check /tmp/scene.log.")


def positions(msg):
    values = dict(zip(msg.name, msg.position))
    if (len(msg.name) != len(msg.position) or len(values) != len(msg.name)
            or any(not math.isfinite(values.get(j, math.nan)) for j in (*ARM, GRIP))):
        raise ValueError("Missing or invalid joint feedback")
    return values


def offset(pose, key):
    if key in AXES:
        axis, sign = AXES[key]
        p = pose.position
        setattr(p, axis, getattr(p, axis) + sign * .005)
    elif key in ("q", "e"):
        # Pre-multiply by a world Z rotation, preserving the actual tool tilt.
        half = math.radians(1) * (1 if key == "q" else -1)
        s, c = math.sin(half), math.cos(half)
        q = pose.orientation
        q.x, q.y = c*q.x-s*q.y, s*q.x+c*q.y
        q.z, q.w = c*q.z+s*q.w, c*q.w-s*q.z
    else:
        raise ValueError("Unknown key")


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

    def call(self, client, request):
        if not client.wait_for_service(timeout_sec=3):
            raise RuntimeError(f"{client.srv_name} unavailable")
        future = client.call_async(request)
        rclpy.spin_until_future_complete(self.node, future, timeout_sec=4)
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

    def step(self, key):
        started = time.monotonic()
        msg = self.feedback()
        current = positions(msg)
        check = GetStateValidity.Request()
        check.robot_state.is_diff = True
        check.robot_state.joint_state = msg
        if key in ("o", "c"):
            increment = .05
            target = min(.7, max(0., current[GRIP] + (increment if key == "c" else -increment)))
            print(f"Knuckle {current[GRIP]:.3f} -> {target:.3f} rad")
            if abs(target-current[GRIP]) < .001:
                print("Gripper already at requested limit.")
                return
            joints = (GRIP,)
            desired = {GRIP: target}
        elif key in JOG:
            joint, change = JOG[key]
            joints = ARM
            desired = current.copy()
            desired[joint] += change
            print(f"{joint} {current[joint]:.3f} -> {desired[joint]:.3f} rad")
        else:
            goal = self.tool(check.robot_state)
            p = goal.pose.position
            print(f"Current XYZ (m) {p.x:.4f} {p.y:.4f} {p.z:.4f}")
            offset(goal.pose, key)
            print(f"Target  XYZ (m) {p.x:.4f} {p.y:.4f} {p.z:.4f}",
                  {"q": "yaw positive", "e": "yaw negative"}.get(key, ""))
            request = GetPositionIK.Request()
            ik = request.ik_request
            ik.group_name, ik.ik_link_name = "ur_manipulator", "grasp_tcp"
            ik.robot_state, ik.pose_stamped = check.robot_state, goal
            ik.timeout.nanosec = 200000000
            ik.avoid_collisions = True
            result = self.call(self.ik, request)
            if result.error_code.val != 1:
                raise ValueError(f"No collision-free IK solution (code {result.error_code.val})")
            joints = ARM
            desired = positions(result.solution.joint_state)

        reference = positions(self.command)
        delta = {j: desired[j] - current[j] for j in joints}
        if max(map(abs, delta.values())) > .15:
            joint = max(delta, key=lambda j: abs(delta[j]))
            raise ValueError(f"{joint} would change by {delta[joint]:+.3f} rad (limit 0.15)")
        # Preserve the small steady tracking offset under gravity on the arm.
        command = {j: reference[j] + delta[j] if joints == ARM else desired[j]
                   for j in joints}
        if any(abs(reference[j]-current[j]) > .02 for j in joints):
            raise ValueError("Controller reference too far from measured state")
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
                    if not future.result().valid:
                        raise ValueError("MoveIt rejected an intermediate or final state")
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
        point.time_from_start.nanosec = 600000000
        action.trajectory.points = [point]
        check_guard()
        print(f"Checks passed in {time.monotonic()-started:.2f} s. Sending step.", flush=True)
        if not self.send(client, action):
            return
        check.robot_state.joint_state = self.feedback()
        after = positions(check.robot_state.joint_state)
        if joints == ARM:
            p = self.tool(check.robot_state).pose.position
            print(f"Measured XYZ (m) {p.x:.4f} {p.y:.4f} {p.z:.4f}")
        else:
            print(f"Measured knuckle {after[GRIP]:.3f} rad")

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
        deadline = time.monotonic()+20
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--fine", action="store_true", help="Accepted for compatibility. Fine steps are now standard.")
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
        print("Fine steps 5 mm / 2 degrees / 0.05 rad")
        tty.setcbreak(0)
        print("Live Isaac Sim control. Tap one key at a time.")
        print(HELP)
        with camera_feeds():
            print("Connecting to Isaac and MoveIt...", flush=True)
            for service in (robot.fk, robot.ik, robot.valid):
                if not service.wait_for_service(timeout_sec=5):
                    raise SystemExit(f"{service.srv_name} unavailable. Check motion window.")
            for client in robot.clients.values():
                if not client.wait_for_server(timeout_sec=5):
                    raise SystemExit("Trajectory controller unavailable. Check motion window.")
            try:
                robot.feedback()
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
            termios.tcflush(0, termios.TCIFLUSH)
            while rclpy.ok():
                print("Ready", flush=True)
                raw = os.read(0, 1)
                if raw in (b"", b"x", b"X", b"\x04"):
                    break
                if raw == b"\x1b":
                    time.sleep(.05)
                    termios.tcflush(0, termios.TCIFLUSH)
                    continue
                key = raw.decode("ascii", errors="ignore").lower()
                if key in AXES or key in JOG or key in ("q", "e", "o", "c"):
                    try:
                        robot.step(key)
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
