#!/usr/bin/env python3
"""Text instruction -> Module 6 detections -> MoveIt Task Constructor pick and place.

Service: /pick_place (ur5e_robotiq_pick_place/srv/PickPlace)
    ros2 service call /pick_place ur5e_robotiq_pick_place/srv/PickPlace \
        "{instruction: 'pick the red cube and place it in the green bin'}"

Two ROS client libraries live in this process: rclpy for the service and the
/detect_object + /get_planning_scene calls, and MTC's own rclcpp binding for planning.
"""
import numpy as np
from sensor_msgs_py.point_cloud2 import read_points_numpy
import os
from pathlib import Path
import copy
import math
import json
import random
import re
import sys
import threading
import time
from collections import deque
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive

import rclcpp
import rclpy
from geometry_msgs.msg import PoseArray, PoseStamped, Vector3Stamped
from moveit.task_constructor import core, stages
from moveit_msgs.msg import MoveItErrorCodes, PlanningSceneComponents
from moveit_task_constructor_msgs.action import ExecuteTaskSolution
from moveit_msgs.srv import GetPlanningScene, GetPositionFK
from rclpy.action import ActionClient
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import PointCloud2, JointState
from std_srvs.srv import Empty

from ur5e_robotiq_pick_place.srv import PickPlace
from ur5e_robotiq_perception.srv import DetectObject

INSTRUCTION = re.compile(
    r"^(?:please\s+)?pick(?:\s+up)?\s+(?:the\s+|a\s+)?(?P<obj>.+?)\s+(?:and\s+)?"
    r"(?:then\s+)?(?:place|put|drop|move)\s+(?:it\s+)?"
    r"(?:on\s+top\s+of|onto|on|into|in|at|to|next\s+to)\s+(?:the\s+|a\s+)?(?P<target>.+?)\s*\.?$")
NUMBER = r"[-+]?\d*\.?\d+"
XY = re.compile(rf"^\(?\s*({NUMBER})\s*[, ]\s*({NUMBER})\s*\)?$")
OCTOMAP = "<octomap>"
NO_PLAN = "no complete plan returned"
# Fixed world coordinates in ur5e_robotiq_scene.usd. Reserve the entire
# bin through the rim for its walls and contents, including previous drops.
BIN_NAMES = {"bin", "box", "container", "box container", "green bin", "green box",
             "green container", "green box container", "green pad"}
BIN_X, BIN_Y, BIN_HEIGHT = .55, .37, .095
BIN_WIDTH, BIN_DEPTH, WALL = .34, .24, .01
HX, HY = BIN_WIDTH / 2 - WALL, BIN_DEPTH / 2 - WALL
# World-aligned dimensions in metres in the default Isaac scene.
ISAAC_SIZES = {
    "red_cube": (.05, .05, .05), "blue_cube": (.05, .05, .05),
    "yellow_cylinder": (.056, .056, .079), "orange_ball": (.061, .061, .061),
    "purple_block": (.095, .045, .045),
}
GRID = .005
SLOT_X, SLOT_Y = HX - .055, HY - .055
DROP_GAP = .04
# In the fixed overhead camera, left is -X and top is +Y. Keep drop
# centers 55 mm inside the walls of the 320 x 220 mm opening.
BIN_TARGETS = dict.fromkeys(BIN_NAMES, (BIN_X, BIN_Y))
for vertical, dy in (("top", SLOT_Y), ("bottom", -SLOT_Y)):
    for horizontal, dx in (("left", -SLOT_X), ("right", SLOT_X)):
        for separator in (" ", "-"):
            for article in ("the ", ""):
                name = f"{vertical}{separator}{horizontal} corner of {article}green bin"
                BIN_TARGETS[name] = (BIN_X + dx, BIN_Y + dy)


class NoBinSpace(ValueError):
    """No unoccupied, visible floor patch fits the requested footprint."""


def free_bin_targets(points, target, footprint, obj_id, *, randomize=False):
    """Find a visible patch of the bin floor in world coordinates."""
    sx, sy = footprint
    if not all(math.isfinite(d) and d > 0 for d in footprint):
        raise ValueError("Invalid object footprint")
    # A circumscribed disk covers any yaw. Leave 6 mm beyond the footprint.
    diameter = max(sx, sy) if obj_id in ("yellow_cylinder", "orange_sphere", "orange_ball") else math.hypot(sx, sy)
    radius = diameter / 2 + .006
    # Rectangular blocks use the commanded world-axis orientation below.
    rectangular = obj_id == "purple_block"
    rx, ry = (sx / 2 + .006, sy / 2 + .006) if rectangular else (radius, radius)
    local = points - [BIN_X, BIN_Y, 0.]
    local = local[(abs(local[:, 0]) < HX) & (abs(local[:, 1]) < HY)]
    floor = local[abs(local[:, 2] - .010) < .003]
    # Missing floor data counts as occupied, including camera occlusions.
    grid = np.histogram2d(floor[:, 0], floor[:, 1], bins=(round(2*HX/GRID), round(2*HY/GRID)),
                          range=((-HX, HX), (-HY, HY)))[0]
    blocked = (np.argwhere(grid == 0) + .5) * GRID - [HX, HY]
    contents = local[(local[:, 2] > .016) & (local[:, 2] < .25)]
    obstacles = np.vstack((blocked, contents[:, :2]))
    height = max(BIN_HEIGHT, float(contents[:, 2].max()) if len(contents) else 0.)
    options = []
    for x in range(-round(HX/GRID), round(HX/GRID)+1):
        for y in range(-round(HY/GRID), round(HY/GRID)+1):
            dx, dy = x * GRID, y * GRID
            if HX - abs(dx) < rx or HY - abs(dy) < ry:
                continue
            if target not in BIN_NAMES:
                tx, ty = BIN_TARGETS[target]
                if dx * (tx - BIN_X) <= 0 or dy * (ty - BIN_Y) <= 0:
                    continue
            ox, oy = obstacles[:, 0] - dx, obstacles[:, 1] - dy
            if rectangular:
                distance = np.maximum(abs(ox) - rx, abs(oy) - ry).min(initial=1.)
            else:
                distance = np.hypot(ox, oy).min(initial=1.) - radius
            if distance < .0035:
                continue
            # Prefer well separated corner slots, then nearby clear locations.
            slot = math.hypot(abs(dx) - SLOT_X, abs(dy) - SLOT_Y)
            options.append((slot, -distance, dx, dy))
    if not options:
        raise NoBinSpace(f"No visible free floor space for this object in {target}. Check the bin and camera.")
    # Keep distinct regions so a failed connection doesn't just move 5 mm.
    # Shuffle the full feasible grid before reducing it to planning alternatives.
    if randomize:
        random.shuffle(options)
    else:
        options.sort()
    targets = []
    for _, _, dx, dy in options:
        point = (BIN_X + dx, BIN_Y + dy, height)
        if all(math.dist(point, other) >= .05 for other in targets):
            targets.append(point)
            if len(targets) == 4:
                break
    return targets


BIN_VIEW_XY = (.50, .10)


def bin_view_retreat(release):
    """Translate the open hand towards the tabletop after clearing the rim."""
    dx, dy = BIN_VIEW_XY[0] - release.x, BIN_VIEW_XY[1] - release.y
    distance = math.hypot(dx, dy)
    direction = Vector3Stamped()
    direction.header.frame_id = "world"
    direction.vector.x = dx / distance
    direction.vector.y = dy / distance
    # Allow 1 cm Cartesian tolerance while staying well clear of the bin.
    return direction, (distance - .01, distance)


def free_bin_target(points, target, footprint, obj_id):
    return free_bin_targets(points, target, footprint, obj_id)[0]


def bin_obstacle(height=BIN_HEIGHT):
    box = CollisionObject(id="green_bin")
    box.header.frame_id = "world"
    box.pose.position.x, box.pose.position.y = BIN_X, BIN_Y
    box.pose.position.z = height / 2
    box.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[BIN_WIDTH, BIN_DEPTH, height])]
    box.primitive_poses = [PoseStamped().pose]
    return box


KNUCKLE = "robotiq_85_left_knuckle_joint"


def approach_index(solution):
    """Find the final arm-only approach before closing, without fixed stage IDs."""
    moves = [(i, sub.trajectory.joint_trajectory) for i, sub in enumerate(solution.sub_trajectory)
             if sub.trajectory.joint_trajectory.points]
    for k, (i, joint) in enumerate(moves):
        if (list(joint.joint_names) == [KNUCKLE] and joint.points[-1].positions[0] > .31
                and k >= 2):
            index, approach = moves[k-1]
            if (len(approach.joint_names) == 6 and KNUCKLE not in approach.joint_names
                    and len(approach.points) >= 2 and
                    set(approach.joint_names).issubset(moves[k-2][1].joint_names)):
                return index
    return None


def target_bounds(obj):
    p, q = obj.pose.position, obj.pose.orientation
    primitive = obj.primitives[0]
    if primitive.type == SolidPrimitive.SPHERE:
        sx = sy = sz = 2 * primitive.dimensions[0]
    else:
        sx, sy, sz = primitive.dimensions
    yaw = 2 * math.atan2(q.z, q.w)
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    return [p.x, p.y, p.z + sz/2, sx*c + sy*s, sy*c + sx*s]


def add_release_pause(solution):
    """Extend the final opening command before the arm retreats."""
    for sub in reversed(solution.sub_trajectory):
        trajectory = sub.trajectory.joint_trajectory
        if list(trajectory.joint_names) != ["robotiq_85_left_knuckle_joint"] or not trajectory.points:
            continue
        last = trajectory.points[-1]
        if len(last.positions) != 1 or not abs(last.positions[0]) < .02:
            break
        hold = copy.deepcopy(last)
        hold.velocities = [0.] * len(last.velocities)
        hold.accelerations = [0.] * len(last.accelerations)
        stamp = hold.time_from_start
        extra, stamp.nanosec = divmod(stamp.nanosec + 600_000_000, 1_000_000_000)
        stamp.sec += extra
        trajectory.points.append(hold)
        return
    raise RuntimeError("Missing sphere release trajectory. No motion requested.")


def cuboid_grasps(block, *, centered=False):
    sx, sy, _ = block.primitives[0].dimensions
    q = block.pose.orientation
    yaw = 2 * math.atan2(q.z, q.w) + (math.pi/2 if sy > sx else 0.)
    span = max(0., max(sx, sy)/2 - .011)
    # TCP X is the closing axis. Only the 45 mm width fits the 85 mm jaws.
    shifts = (0.,) if centered else (0., span, -span, .8*span, -.8*span)
    flips = (math.pi/2, -math.pi/2)
    if not centered:
        flips += (math.pi/2+.18, math.pi/2-.18, math.pi/2+.32, math.pi/2-.32)
    for shift in shifts:
        for flip in flips:
            pose = PoseStamped(header=block.header, pose=copy.deepcopy(block.pose))
            pose.pose.position.x += shift * math.cos(yaw)
            pose.pose.position.y += shift * math.sin(yaw)
            rot = pose.pose.orientation
            rot.x = rot.y = 0.
            rot.z, rot.w = math.sin((yaw+flip)/2), math.cos((yaw+flip)/2)
            yield pose


def table_spot_reserved(objects, target_id, tx, ty):
    """Screen the 14 cm release patch against tracked loose objects."""
    for name, obj in objects.items():
        if name in (target_id, "preview_table", "green_bin", "green_bin_please"):
            continue
        # Detector objects have one centered primitive in world coordinates.
        # MTC still checks the full geometry for every candidate.
        if obj.header.frame_id != "world" or len(obj.primitives) != 1:
            continue
        primitive = obj.primitives[0]
        if primitive.type == SolidPrimitive.SPHERE:
            radius = primitive.dimensions[0]
        elif primitive.type == SolidPrimitive.BOX:
            radius = math.hypot(*primitive.dimensions[:2]) / 2
        else:
            continue
        pos = obj.pose.position
        if max(abs(pos.x - tx), abs(pos.y - ty)) <= .07 + radius:
            return True
    return False


def validate_table_depth(points, support_z):
    visible = points[np.isfinite(points).all(axis=1)
                     & (abs(points[:, 2]-support_z) < .005)
                     & (abs(points[:, 0]-.44) < .65) & (abs(points[:, 1]) < .50)]
    if len(visible) < 500 or np.min(np.ptp(visible[:, :2], axis=0)) < .30:
        raise RuntimeError("Empty filtered depth and insufficient fresh tabletop depth.")


def retrieval_bin(points, target):
    """Keep the rim, floor and occupied depth cells around the selected object."""
    box = CollisionObject(id="green_bin")
    box.header.frame_id = "world"
    def add(x, y, sx, sy, height):
        pose = PoseStamped().pose
        pose.position.x, pose.position.y, pose.position.z = float(x), float(y), float(height/2)
        box.primitives.append(SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[sx, sy, float(height)]))
        box.primitive_poses.append(pose)

    # Leave 1 mm clearance beneath the detected object's support surface.
    add(BIN_X, BIN_Y, BIN_WIDTH, BIN_DEPTH, .009)
    for sign in (-1, 1):
        add(BIN_X + sign*(HX+WALL/2), BIN_Y, WALL, BIN_DEPTH, BIN_HEIGHT)
        add(BIN_X, BIN_Y + sign*(HY+WALL/2), 2*HX, WALL, BIN_HEIGHT)
    pos, q = target.pose.pose.position, target.pose.pose.orientation
    yaw = 2 * math.atan2(q.z, q.w)
    dx, dy = points[:, 0]-pos.x, points[:, 1]-pos.y
    x = dx*math.cos(yaw) + dy*math.sin(yaw)
    y = dy*math.cos(yaw) - dx*math.sin(yaw)
    inside = (abs(points[:, 0]-BIN_X) < HX) & (abs(points[:, 1]-BIN_Y) < HY)
    if inside.sum() < 100:
        raise ValueError("Missing depth inside green bin.")
    selected = ((abs(x) < target.size.x/2+.006) & (abs(y) < target.size.y/2+.006)
                & (points[:, 2] <= pos.z+target.size.z/2+.004))
    # The simulated arm is also visible to the overhead depth camera.
    # Do not turn its silhouette into obstacles or assume hidden cells are free.
    if np.any(inside & (points[:, 2] >= .25)):
        raise ValueError("View of bin obstructed. Move the arm home and retry retrieval.")
    other = points[inside & ~selected & (points[:, 2] > .016)]
    cells = {}
    for px, py, z in other:
        key = (math.floor(px*200), math.floor(py*200))
        cells[key] = max(cells.get(key, 0.), z)
    for (i, j), height in cells.items():
        add((i+.5)/200, (j+.5)/200, .005, .005, height)
    return box


def matches_selection(result, expected):
    """Check the actual detector box used by MTC against the selected cluster."""
    pos = result.pose.pose.position
    q = result.pose.pose.orientation
    yaw = 2 * math.atan2(q.z, q.w)
    c, s = abs(math.cos(yaw)), abs(math.sin(yaw))
    size = result.size
    x, y, top, width, depth = expected
    return (math.hypot(pos.x-x, pos.y-y) <= .015
            and abs(pos.z + size.z/2 - top) <= .015
            and abs(c*size.x + s*size.y - width) <= .020
            and abs(s*size.x + c*size.y - depth) <= .020)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


class DepthStream:
    """Keep a stable subscription while the multithreaded executor spins."""
    def __init__(self, node, topic, group, qos=qos_profile_sensor_data):
        self.condition = threading.Condition()
        self.frame = None
        self.cutoff = None
        self.subscription = node.create_subscription(
            PointCloud2, topic, self.receive, qos, callback_group=group)

    def receive(self, msg):
        with self.condition:
            if (self.cutoff is not None and self.frame is None
                    and msg.header.frame_id == "scene_camera_optical"
                    and Time.from_msg(msg.header.stamp).nanoseconds > self.cutoff):
                self.frame = msg
                self.condition.notify_all()

    def after(self, cutoff, timeout):
        # PickPlace requests are serialized by their callback group.
        with self.condition:
            self.cutoff = cutoff
            try:
                self.condition.wait_for(lambda: self.frame is not None, timeout)
                return self.frame
            finally:
                self.frame = self.cutoff = None


def active_guard(path=Path("/tmp/ur5e-isaac-wall-guard")):
    """Local Isaac session identity, valid only while physics steps advance."""
    # Isaac replaces the heartbeat file atomically. A reader descheduled after
    # open() can still hold the old inode. Reopen once only for a superseded
    # active heartbeat, never for a stop, a different PID or an invalid record.
    try:
        first_pid = None
        for attempt in range(2):
            with path.open() as stream:
                state, raw_pid, stamp = stream.read().split()
                pid = int(raw_pid)
                age = time.monotonic() - float(stamp)
                if state != "active" or pid <= 0 or (first_pid is not None and pid != first_pid):
                    print(f"Isaac guard state={state} pid={pid} first_pid={first_pid}", flush=True)
                    return None
                if 0 <= age < 2.:
                    os.kill(pid, 0)
                    return pid
                if attempt == 0 and age >= 2. and not os.path.samestat(os.fstat(stream.fileno()), path.stat()):
                    first_pid = pid
                    continue
                print(f"Isaac guard invalid heartbeat age={age:.3f}s pid={pid}", flush=True)
                return None
    except (ValueError, OSError, OverflowError) as exc:
        print(f"Isaac guard check failed: {exc!r}", flush=True)
    return None


class PickPlaceNode(Node):
    def __init__(self, mtc_node):
        super().__init__("pick_place")
        p = self.declare_parameter
        self.arm = p("arm_group", "ur_manipulator").value
        self.eef = p("eef", "robotiq_gripper").value
        self.hand_frame = p("hand_frame", "grasp_tcp").value
        self.grasp_depth = p("grasp_depth", 0.01).value
        self.fingertip_clearance = p("fingertip_clearance", 0.018).value
        self.approach = (p("approach_min", 0.05).value, p("approach_max", 0.12).value)
        self.lift = (p("lift_min", 0.05).value, p("lift_max", 0.15).value)
        self.place_clearance = p("place_clearance", 0.005).value
        self.velocity_scaling = p("velocity_scaling", 0.2).value
        self.acceleration_scaling = p("acceleration_scaling", 0.2).value
        self.place_connect_timeout = p("place_connect_timeout", 5.0).value
        self.planning_timeout = p("planning_timeout", 90.0).value
        self.guard_session = None
        self.use_detection = p("use_detection", True).value
        self.table_x = p("table_x", 0.36).value
        self.table_y = p("table_y", 0.075).value
        self.floor_x = p("floor_x", 0.50).value
        self.floor_y = p("floor_y", -0.20).value
        self.support_z = p("support_z", 0.0).value
        urdf = p("robot_description", "").value
        # every gripper link may touch the object and the Octomap during the task
        self.hand_links = sorted(set(re.findall(r'<link\s+name="(robotiq_85_[^"]+)"', urdf)))
        if not self.hand_links:
            raise RuntimeError("no robotiq_85_* links found in robot_description")

        self.mtc_node = mtc_node
        self.task = None  # keep the last task alive so RViz can still show it

        io = ReentrantCallbackGroup()
        self.filtered_depth = DepthStream(self, "/camera/depth_pcl_filtered", io)
        # Isaac publishes reliable raw clouds. MoveIt filtered clouds are best effort.
        self.raw_depth = DepthStream(self, "/camera/depth_pcl", io, qos=1)
        self.clear_map = self.create_client(Empty, "/clear_octomap", callback_group=io)
        self.received = threading.Condition()
        self.selections = deque(maxlen=8)
        self.openings = deque(maxlen=8)
        self.create_subscription(JointState, "/grasp_preopening", self._opening, 8, callback_group=io)
        self.create_subscription(PoseArray, "/grasp_selected_tcp", self._selected, 8, callback_group=io)
        self.detect_client = self.create_client(DetectObject, "/detect_object", callback_group=io)
        self.fk_client = self.create_client(GetPositionFK, "/compute_fk", callback_group=io)
        self.scene_client = self.create_client(GetPlanningScene, "/get_planning_scene", callback_group=io)
        self.execute_client = ActionClient(self, ExecuteTaskSolution, "/execute_task_solution", callback_group=io)
        self.create_service(PickPlace, "/pick_place", self._on_request,
                            callback_group=MutuallyExclusiveCallbackGroup())
        self.get_logger().info("Ready: /pick_place")

    # ---------- ROS helpers ----------
    def _call(self, client, request, timeout):
        if not client.wait_for_service(timeout_sec=3.0):
            return None, f"{client.srv_name} is not available"
        done = threading.Event()
        future = client.call_async(request)
        future.add_done_callback(lambda _: done.set())
        if not done.wait(timeout):
            if client is self.scene_client:
                client.remove_pending_request(future)
            return None, f"{client.srv_name} timed out"
        return future.result(), ""

    def _read_scene(self, request):
        """Only repeat read-only scene queries within the same Isaac session."""
        session = self.guard_session
        if not session:
            return self._call(self.scene_client, request, 5.)
        client = self.scene_client
        for attempt in range(1, 5):
            if active_guard() != session:
                return None, "Isaac guard lost before planning scene read."
            result, error = self._call(client, request, 15.)
            if active_guard() != session:
                return None, "Isaac guard lost during planning scene read."
            if error != f"{client.srv_name} timed out":
                return result, error
            self.get_logger().warning(
                f"{error} after 15s (attempt {attempt}/4, components={request.components.components})")
        return None, f"{client.srv_name} timed out after 4 attempts. Check Isaac."

    def _scene_objects(self):
        req = GetPlanningScene.Request()
        req.components.components = (PlanningSceneComponents.WORLD_OBJECT_NAMES
                                     | PlanningSceneComponents.WORLD_OBJECT_GEOMETRY)
        res, err = self._read_scene(req)
        if res is None:
            return None, err
        return {o.id: o for o in res.scene.world.collision_objects}, ""

    def _isaac_contacts(self, task, boxes=(), target=None):
        """Task-local permissions. Never add arm or support links to these pairs."""
        if not self.get_parameter("use_sim_time").value:
            return
        existing, err = self._scene_objects()
        if existing is None:
            raise RuntimeError(err)
        bins = {"green_bin", "green_bin_please"}
        items = {box.id for box in [*existing.values(), *boxes]
                 if box.type.db == "ur5e_detector"}
        if target:
            items.add(target)
        items -= bins | {"table", "preview_table", "floor", "workbench", "tabletop"}
        links = set(re.findall(r'<link\s+name="([^"]+)"', self.get_parameter("robot_description").value))
        if items & links:
            raise ValueError("Object ID conflicts with a robot link")
        stage = stages.ModifyPlanningScene("Isaac gripper and payload contacts")
        for name in sorted(bins | {OCTOMAP}):
            stage.allowCollisions(name, self.hand_links + sorted(items), True)
        for name in sorted(items):
            stage.allowCollisions(name, self.hand_links + sorted(items - {name}), True)
        task.add(stage)

    def _support(self, query):
        # A plane has no detector box. Use the original scene's floor drop point.
        surface = query.strip().removeprefix("the ")
        if surface in BIN_TARGETS:
            pose = PoseStamped()
            pose.header.frame_id = "world"
            pose.pose.position.x, pose.pose.position.y = BIN_TARGETS[surface]
            pose.pose.position.z = BIN_HEIGHT + DROP_GAP
            return ("green_bin", pose, (0., 0., 0.)), ""
        on_table = surface in ("table", "tabletop", "table top", "workbench")
        if on_table or surface in ("floor", "ground", "ground plane"):
            pose = PoseStamped()
            pose.header.frame_id = "world"
            pose.pose.position.x = self.table_x if on_table else self.floor_x
            pose.pose.position.y = self.table_y if on_table else self.floor_y
            pose.pose.position.z = self.support_z
            pose.pose.orientation.w = 1.0
            return (surface, pose, (0., 0., 0.)), ""
        return self._locate(query)

    def _locate(self, query):
        """Return (object_id, PoseStamped centre, (sx, sy, sz)) for a text query."""
        if self.use_detection:
            res, err = self._call(self.detect_client, DetectObject.Request(query=query), 60.0)
            if res is None:
                return None, err
            if not res.success:
                return None, res.message
            self.get_logger().info(res.message)
            return (res.object_id, res.pose, (res.size.x, res.size.y, res.size.z)), ""
        objects, err = self._scene_objects()
        if objects is None:
            return None, err
        obj = objects.get(slug(query))
        if obj is None or not obj.primitives:
            return None, f"no object '{slug(query)}' in the planning scene (known: {sorted(objects)})"
        pose = PoseStamped()
        pose.header.frame_id = obj.header.frame_id
        pose.pose = obj.pose
        return (obj.id, pose, tuple(obj.primitives[0].dimensions[:3])), ""

    def _opening(self, msg):
        if (msg.name != ["robotiq_85_left_knuckle_joint"] or len(msg.position) != 1
                or not 0 <= msg.position[0] <= .30):
            return
        with self.received:
            self.openings.append(msg)
            self.received.notify_all()

    def _selected(self, msg):
        with self.received:
            self.selections.append(msg)
            self.received.notify_all()

    def _learned_hand(self, plan_only):
        req = GetPlanningScene.Request()
        req.components.components = (PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS |
                                     PlanningSceneComponents.ROBOT_STATE)
        snapshot, err = self._read_scene(req)
        if not snapshot:
            raise RuntimeError(err)
        state = snapshot.scene.robot_state
        held = [a.object.id for a in state.attached_collision_objects]
        joints = dict(zip(state.joint_state.name, state.joint_state.position))
        if not plan_only:
            if not self.get_parameter("use_sim_time").value or not self.use_detection:
                raise RuntimeError("GraspGenX execution requires the Isaac Sim launch configuration.")
            if held or not abs(joints.get("robotiq_85_left_knuckle_joint", math.inf)) < .02:
                raise RuntimeError("GraspGenX needs an open, empty gripper.")
        return held, joints

    @staticmethod
    def _clearance_goal(joints):
        # The startup lift would lower the arm after a previous return home.
        shoulder = joints.get("shoulder_lift_joint")
        if shoulder is None or not math.isfinite(shoulder):
            raise RuntimeError("Missing or invalid shoulder lift position.")
        if shoulder > -.35:
            return {"shoulder_lift_joint": -.35}
        return None

    def _valid_tcps(self, selection, result):
        center = result.pose.pose.position
        size = result.size
        radius = .5 * math.hypot(size.x, size.y, size.z) + .04
        candidates = []
        for rank, pose in enumerate(selection.poses[:6], 1):
            q, pos = pose.orientation, pose.position
            distance = math.dist((pos.x, pos.y, pos.z), (center.x, center.y, center.z))
            if not math.isclose(math.hypot(q.x, q.y, q.z, q.w), 1., abs_tol=1e-5):
                self.get_logger().warning(f"Skipping GraspGenX TCP {rank}: invalid orientation")
            elif not distance < radius:
                self.get_logger().warning(
                    f"Skipping GraspGenX TCP {rank}: distance {distance:.4f} m outside radius {radius:.4f} m")
            else:
                candidates.append(PoseStamped(header=selection.header, pose=pose))
        return candidates

    def _refresh_grasp_map(self, held, joints):
        # A held-object preview uses a hypothetical hand. Leave the live map alone.
        if (not self.use_detection or not self.get_parameter("use_sim_time").value
                or held or not abs(joints.get("robotiq_85_left_knuckle_joint", math.inf)) < .02):
            return
        reply, err = self._call(self.clear_map, Empty.Request(), 5.)
        if reply is None:
            raise RuntimeError(err)
        # The filtered stream is throttled in simulation time, but this wait uses wall time.
        cloud = self.filtered_depth.after(self.get_clock().now().nanoseconds, 30.)
        if cloud is None:
            raise RuntimeError("No fresh filtered depth after OctoMap reset. Check Isaac playback.")
        req = GetPlanningScene.Request()
        req.components.components = PlanningSceneComponents.OCTOMAP
        snapshot, err = self._read_scene(req)
        if snapshot is None or not snapshot.scene.world.octomap.octomap.data:
            raise RuntimeError(err or "MoveIt OctoMap still empty after depth update.")
        if not (cloud.width and cloud.height and cloud.data):
            # Known collision geometry can mask every camera return. Require
            # independent evidence of a live workspace before accepting this.
            objects, err = self._scene_objects()
            if not objects or not {"preview_table", "green_bin"}.issubset(objects):
                raise RuntimeError(err or "Empty filtered depth without table and bin collision geometry.")
            validate_table_depth(self._bin_points(), self.support_z)
            self.get_logger().info("Empty filtered frame. Verified raw table depth and scene geometry.")
        self.get_logger().info("Pick: refreshed OctoMap and verified fresh depth")

    def _transfer(self, obj, target, plan_only, *, use_graspgenx, expected=None, ground_truth=None,
                  clear_step=None):
        obj, target = obj.removesuffix(" please"), target.removesuffix(" please")
        obj = re.sub(r" from (?:the )?green bin$", " from the green bin", obj)
        retrieval = obj.endswith(" from the green bin")
        if retrieval and target not in ("table", "tabletop", "workbench"):
            return False, "Use the table as the destination for bin retrieval."
        held, joints = self._learned_hand(plan_only)
        clearance_goal = self._clearance_goal(joints)
        if obj == target or slug(obj) in held or slug(target) in held:
            return False, "Choose distinct objects on the table."
        self._refresh_grasp_map(held, joints)
        table = CollisionObject(id="preview_table")
        table.header.frame_id = "world"
        table.pose.position.x = .44
        table.pose.position.z = self.support_z - .0235
        table.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[1.32, 1.02, .045])]
        table.primitive_poses = [PoseStamped().pose]
        boxes = [table]
        pregrasp = None
        def selection_for(header):
            with self.received:
                return self.received.wait_for(
                    lambda: next((m for m in self.selections if m.header == header), None),
                    timeout=40.)

        for query in (target, obj):
            if query == target and target in BIN_TARGETS.keys() | {"table", "tabletop", "workbench"}:
                (_, place, _), _ = self._support(target)
                place.pose.position.z += self.place_clearance
                continue
            # Only resample when no usable candidate remains, never a motion request.
            attempts = 3 if query == obj else 1
            for attempt in range(1, attempts + 1):
                with self.received:
                    self.selections.clear()
                    self.openings.clear()
                if ground_truth:
                    result, err = self._ground_truth_object(ground_truth), ""
                else:
                    result, err = self._call(self.detect_client, DetectObject.Request(query=query, dry_run=True), 60.)
                if not result or not result.success:
                    return False, err if not result else result.message
                if result.pose.header.frame_id != "world":
                    return False, "Expected world coordinates."
                if expected is not None and not matches_selection(result, expected):
                    return False, "Detection differs from selected cluster. Rescan before trying again."
                if not use_graspgenx:
                    candidates = None
                    break
                selection = selection_for(result.pose.header)
                if selection is None:
                    return False, f"No matching cloud response for {query}. Check the grasps node."
                if query == target:
                    break
                candidates = self._valid_tcps(selection, result)
                if candidates:
                    with self.received:
                        opening = self.received.wait_for(
                            lambda: next((m for m in self.openings if m.header == selection.header), None),
                            timeout=3.)
                    if not opening:
                        return False, "Missing matching GraspGenX opening. No motion requested."
                    pregrasp = opening.position[0]
                    self.get_logger().info(f"Screened pregrasp opening {pregrasp:.3f} rad")
                    break
                self.get_logger().info(f"{obj}: no valid grasp on attempt {attempt}/{attempts}")
            else:
                reason = f"No valid GraspGenX pose for {obj} after {attempts} detections"
                if not retrieval:
                    return False, reason + ". No motion requested."
                candidates = []
            box = CollisionObject(id=result.object_id, header=result.pose.header, pose=result.pose.pose)
            box.type.db, box.type.key = "ur5e_detector", result.object_id
            size = result.size
            box.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[size.x,size.y,size.z])]
            box.primitive_poses = [PoseStamped().pose]
            if retrieval and result.object_id in ("orange_sphere", "orange_ball"):
                # A rotated jaw pair clips the corners of a cube proxy.
                box.primitives = [SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[size.z/2])]
            boxes.append(box)
            if query == target:
                place = copy.deepcopy(result.pose)
                place.pose.position.z += size.z/2 + self.place_clearance
        if retrieval:
            points = self._bin_points()
            objects, err = self._scene_objects()
            if objects is None:
                return False, err or "Cannot check table occupancy."
            for tx, ty in [(self.table_x, self.table_y), (.50, -.20), (.32, -.25),
                           (.66, -.25), (.33, -.08), (.66, -.08)]:
                if table_spot_reserved(objects, result.object_id, tx, ty):
                    self.get_logger().info(f"Skipping occupied MoveIt table area at ({tx}, {ty})")
                    continue
                region = points[(abs(points[:, 0]-tx) < .07) & (abs(points[:, 1]-ty) < .07)]
                floor = region[abs(region[:, 2]-self.support_z) < .004]
                if len(floor) >= 500 and not np.any(region[:, 2] > self.support_z+.01):
                    place.pose.position.x, place.pose.position.y = tx, ty
                    self.get_logger().info(f"Clear table area at ({tx}, {ty})")
                    break
            else:
                return False, "Table release area is occupied or obscured. No motion requested."
            boxes.append(retrieval_bin(points, result))
        if retrieval and result.object_id in ("orange_sphere", "orange_ball"):
            place.pose.position.z = self.support_z + min(.002, self.place_clearance)
        place.pose.position.z += size.z/2
        generator = "GraspGenX" if use_graspgenx else "MTC"
        label = f"{generator} {obj} -> {target}"
        if held:
            label += f" (hypothetical empty hand, excluded {held})"
        self.get_logger().info(label)
        adaptive = use_graspgenx and retrieval
        if candidates or not adaptive:
            ok, msg = self._run_task(result.object_id, size.z, place, plan_only, learned=(candidates, boxes, held, clearance_goal, retrieval, pregrasp),
                                     destination=target, footprint=(size.x, size.y),
                                     random_drop=clear_step is not None or (ground_truth is not None and ground_truth != "red_cube"),
                                     clear_step=clear_step)
            # Recover only when nothing has moved.
            if ok or not adaptive or NO_PLAN not in msg:
                return ok, f"{label}: {msg}"
            reason = "MTC rejected every GraspGenX candidate"
        ok, msg = self._adaptive_retry(result, boxes, place, plan_only, reason)
        return ok, f"{label}: {msg}"

    def _adaptive_retry(self, result, boxes, place, plan_only, reason):
        """Step 4: one wrist observation, then screen jaw angles and openings."""
        if plan_only:
            return False, (f"{reason}. Execution would inspect the object with the wrist camera "
                           "and screen adapted grasps. No motion requested.")
        obj_id = result.object_id
        bounds = target_bounds(next(box for box in boxes if box.id == obj_id))
        self.get_logger().info(f"{reason}. Moving to a wrist observation pose.")
        ok, msg = self._observe(bounds, boxes)
        if not ok:
            return False, msg
        wrist = None
        try:
            from wrist_refinement import capture_closeup
            wrist = capture_closeup(bounds, self.get_clock().now().nanoseconds, include_cloud=True)
        except (ImportError, RuntimeError, ValueError, TimeoutError) as exc:
            msg = f"Wrist observation unavailable ({exc})"
        # Always clear the overhead view before using it again.
        ok, home = self._run_task(obj_id, 0., None, False, op="home")
        if not ok:
            return False, f"Return home after observation failed: {home}"
        held, joints = self._learned_hand(False)
        blocked = "Observation complete, home and empty. Object reported as blocked."
        if wrist is None:
            return False, f"{reason}. {msg}. {blocked}"
        self._refresh_grasp_map(held, joints)
        try:
            from adaptive_grasp import alternatives, screen
            overhead = self._bin_points()
            q = result.pose.pose.orientation
            ranked, face = alternatives(wrist, overhead, bounds, 2 * math.atan2(q.z, q.w),
                                        [BIN_X, BIN_Y, HX, HY], guarded=self.guard_session is not None)
            candidates, pregrasp = screen(ranked, face) if ranked else ([], None)
            boxes = [box for box in boxes if box.id != "green_bin"] + [retrieval_bin(overhead, result)]
        except (ImportError, RuntimeError, ValueError, TimeoutError) as exc:
            return False, f"{reason}. Adapted grasp unavailable ({exc}). Object reported as blocked."
        if not candidates:
            return False, f"{reason}. No adapted grasp clears the neighbours. {blocked}"
        self.get_logger().info(f"{len(candidates)} adapted grasps, pregrasp {pregrasp:.3f} rad")
        ok, msg = self._run_task(obj_id, result.size.z, place, False,
                                 learned=(candidates, boxes, held, self._clearance_goal(joints), True, pregrasp),
                                 destination="table", footprint=(result.size.x, result.size.y))
        if not ok and NO_PLAN in msg:
            return False, f"{reason}. Adapted grasps have no complete plan. {blocked}"
        return ok, "Adapted grasp after wrist observation. " + msg

    def _observe(self, bounds, boxes):
        """Plan and execute one collision-checked top-down wrist view."""
        held, joints = self._learned_hand(False)
        existing, err = self._scene_objects()
        if existing is None:
            return False, err or "Cannot read the planning scene."
        x, y, top = bounds[:3]
        for height in (.10, .14):
            task = core.Task()
            task.name = "wrist observation"
            task.properties["timeout"] = min(self.planning_timeout, 30.)
            task.loadRobotModel(self.mtc_node)
            pipeline = core.PipelinePlanner(self.mtc_node, "ompl", "RRTConnectkConfigDefault")
            pipeline.max_velocity_scaling_factor = self.velocity_scaling
            pipeline.max_acceleration_scaling_factor = self.acceleration_scaling
            joint_planner = core.JointInterpolationPlanner()
            joint_planner.max_velocity_scaling_factor = self.velocity_scaling
            joint_planner.max_acceleration_scaling_factor = self.acceleration_scaling
            task.add(stages.CurrentState("current"))
            self._isaac_contacts(task, boxes)
            scene = stages.ModifyPlanningScene("bin and contents")
            if "green_bin_please" in existing:
                scene.removeObject("green_bin_please")
            for box in boxes:
                scene.addObject(box)
            task.add(scene)
            clearance = self._clearance_goal(joints)
            if clearance is not None:
                lift = stages.MoveTo("clear tabletop", joint_planner)
                lift.group = self.arm
                lift.setGoal(clearance)
                task.add(lift)
            goal = PoseStamped()
            goal.header.frame_id = "world"
            p, q = goal.pose.position, goal.pose.orientation
            p.x, p.y, p.z = float(x), float(y), float(top + height)
            # Tool axis straight down. The wrist camera looks towards it.
            q.x, q.y, q.z, q.w = 1., 0., 0., 0.
            frame = PoseStamped()
            frame.header.frame_id = self.hand_frame
            move = stages.MoveTo("wrist observation", pipeline)
            move.group = self.arm
            move.ik_frame = frame
            move.setGoal(goal)
            task.add(move)
            self.task = task
            try:
                planned = task.plan(max_solutions=1)
            except Exception as e:  # noqa: BLE001
                return False, f"observation setup failed: {e}"
            if planned and task.solutions:
                solution = task.solutions[0]
                task.publish(solution)
                ok, msg = self._execute(solution.toMsg())
                return ok, msg if ok else "Observation motion failed: " + msg
        return False, "No collision-free wrist observation pose. Object reported as blocked."

    # ---------- service ----------
    def _ground_truth_object(self, object_id):
        """Use a fresh Isaac transform in the same box format as the detector."""
        from rclpy.wait_for_message import wait_for_message
        from tf2_msgs.msg import TFMessage

        # Keep this one-shot subscription outside the task executor.
        reader = rclpy.create_node("expert_cube_reader")
        try:
            ok, msg = wait_for_message(TFMessage, reader, "/ground_truth/objects",
                                       qos_profile=qos_profile_sensor_data, time_to_wait=5.)
        finally:
            reader.destroy_node()
        if not ok:
            raise RuntimeError("No fresh Isaac object poses.")
        item, = [t for t in msg.transforms if t.child_frame_id == object_id
                 and t.header.frame_id == "world"]
        xyz = item.transform.translation
        size = ISAAC_SIZES[object_id]
        # Match VLA_Learning/randomize_object.py with 1 mm of settling tolerance.
        randomized = (.239 <= xyz.x <= .711 and -.451 <= xyz.y <= .166
                      and .299 <= math.hypot(xyz.x, xyz.y) <= .741)
        # The original blue cube starts beside the bin, outside the sampling area.
        original_blue = object_id == "blue_cube" and math.hypot(xyz.x-.31, xyz.y-.29) <= .001
        if not ((randomized or original_blue) and abs(xyz.z-size[2]/2) < .002):
            raise ValueError(f"{object_id} outside randomized tabletop area.")
        result = DetectObject.Response(success=True, object_id=object_id)
        result.pose.header = item.header
        pos = result.pose.pose.position
        pos.x, pos.y, pos.z = xyz.x, xyz.y, xyz.z
        result.pose.pose.orientation = item.transform.rotation
        result.size.x, result.size.y, result.size.z = size
        return result

    def _isaac_transfer(self, object_id, clear_step, plan_only):
        # The first depth scan precedes the planned home stage. An interrupted
        # retreat can leave the open hand obscuring the bin even after a reset.
        for attempt in range(2):
            try:
                return self._transfer(
                    object_id.replace("_", " "), "green bin", plan_only,
                    use_graspgenx=False, ground_truth=object_id, clear_step=clear_step)
            except NoBinSpace as exc:
                if plan_only or clear_step != 1 or attempt:
                    return False, str(exc)
                if not self.guard_session or active_guard() != self.guard_session:
                    return False, "Isaac guard unavailable before bin rescan."
                self._learned_hand(False)
                self.get_logger().info("First bin scan blocked. Moving home before one fresh scan.")
                ok, reason = self._run_task("home", 0., None, False, op="home")
                if not ok:
                    self.get_logger().error(reason)
                    return False, "Cannot clear the bin view. Check Isaac before retrying."
                # Rebuild the map, object pose and plan from the new arm state.

    def _on_request(self, req, res):
        self.guard_session = active_guard() if self.get_parameter("use_sim_time").value else None
        text = req.instruction.strip().lower()
        clearing = text.startswith("isaac_clear_table ")
        if clearing or text.startswith("isaac_ground_truth "):
            fields = text.split()
            clear_step = None
            if clearing:
                if len(fields) != 3 or fields[2] not in {str(i) for i in range(1, len(ISAAC_SIZES)+1)}:
                    res.message = "Expected isaac_clear_table <object> <step>. Restart the recorder."
                    return res
                clear_step = int(fields[2])
            elif len(fields) != 2:
                res.message = "Expected isaac_ground_truth <object>."
                return res
            object_id = fields[1]
            if object_id not in ISAAC_SIZES:
                res.message = "Unknown Isaac object."
                return res
            if not self.guard_session:
                res.message = "Requires an active Isaac Sim wall guard."
                return res
            try:
                res.success, res.message = self._isaac_transfer(object_id, clear_step, req.plan_only)
            except Exception as exc:
                res.message = f"Isaac transfer failed: {exc}"
            return res
        if text.startswith("inventory_push "):
            try:
                from push_task import run_push
                res.success, res.message = run_push(self, json.loads(text.removeprefix("inventory_push ")),
                                                    req.plan_only, retrieval_bin)
            except Exception as exc:
                res.success, res.message = False, f"Reposition stopped: {exc}"
            return res
        if text.startswith("inventory_transfer "):
            try:
                data = json.loads(text.removeprefix("inventory_transfer "))
                name, target, grasp = data["name"], data["destination"], data["grasp"]
                if (not re.fullmatch(r"[a-z][a-z0-9 -]{0,59}", name) or " from " in name
                        or target not in ("table", "green bin") or grasp not in ("mtc", "graspgenx")):
                    raise ValueError("Invalid inventory transfer")
                if target == "table":
                    name += " from the green bin"
                res.success, res.message = self._transfer(
                    name, target, req.plan_only, use_graspgenx=grasp == "graspgenx",
                    expected=tuple(data["bounds"]))
            except Exception as exc:
                res.message = f"Inventory transfer failed: {exc}"
            return res
        if text.startswith("graspgenx "):
            match = INSTRUCTION.fullmatch(text.removeprefix("graspgenx ").strip())
            if not match:
                res.message = "Use graspgenx pick the blue cube and place it in the green bin"
                return res
            try:
                res.success, res.message = self._transfer(match["obj"], match["target"], req.plan_only, use_graspgenx=True)
            except Exception as exc:
                res.message = f"GraspGenX request failed: {exc}"
            return res
        if text.startswith("skill "):
            try:
                res.success, res.message = self._skill(text[6:], req.plan_only)
            except Exception as exc:
                res.message = str(exc)
            return res
        match = INSTRUCTION.match(text)
        if not match:
            res.message = ("could not parse the instruction; use e.g. 'pick the red cube and place it in "
                           "the green bin' or 'pick the red cube and put it at 0.5 0.3'")
            return res
        obj_query, target_text = match["obj"], match["target"]
        if re.search(r" from (?:the )?green bin$", obj_query):
            try:
                res.success, res.message = self._transfer(obj_query, target_text, req.plan_only, use_graspgenx=False)
            except Exception as exc:
                res.message = f"MTC retrieval failed: {exc}"
            return res
        self.get_logger().info(f"pick '{obj_query}' -> place on '{target_text}'")

        found, err = self._locate(obj_query)
        if not found:
            res.message = f"object '{obj_query}': {err}"
            return res
        obj_id, obj_pose, obj_size = found

        xy = XY.match(target_text)
        if xy:
            surface_z = self.support_z
            place_x, place_y = float(xy[1]), float(xy[2])
            target_desc = f"({place_x:.2f}, {place_y:.2f})"
        else:
            target, err = self._support(target_text)
            if not target:
                res.message = f"target '{target_text}': {err}"
                return res
            _, target_pose, target_size = target
            surface_z = target_pose.pose.position.z + target_size[2] / 2.0
            place_x, place_y = target_pose.pose.position.x, target_pose.pose.position.y
            target_desc = f"'{target_text}' at ({place_x:.2f}, {place_y:.2f}), top z={surface_z:.3f}"

        if target_text in BIN_TARGETS:
            target_desc = target_text
        place_pose = copy.deepcopy(obj_pose)
        place_pose.pose.position.x = place_x
        place_pose.pose.position.y = place_y
        place_pose.pose.position.z = surface_z + obj_size[2] / 2.0 + self.place_clearance

        try:
            ok, msg = self._run_task(obj_id, obj_size[2], place_pose, plan_only=req.plan_only,
                                     destination=target_text, footprint=obj_size[:2])
        except Exception as e:  # noqa: BLE001 - never leave the service caller hanging
            self.get_logger().error(f"task failed: {e!r}")
            ok, msg = False, f"error: {e}"
        res.success = ok
        res.message = f"{obj_id} -> {target_desc}: {msg}"
        self.get_logger().info(res.message)
        return res

    def _skill(self, command, plan_only):
        # The planning scene, not a conversational assertion, determines attachment.
        op, _, query = command.partition(" ")
        req = GetPlanningScene.Request()
        req.components.components = PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        scene, err = self._read_scene(req)
        if not scene:
            return False, err
        attached = scene.scene.robot_state.attached_collision_objects
        if op == "place":
            if len(attached) != 1 or attached[0].link_name != self.hand_frame:
                return False, "No single object attached at the gripper."
            obj = attached[0].object
            height = obj.primitives[0].dimensions[2]
            target, err = self._support(query)
            if not target:
                return False, err
            _, pose, size = target
            pose.pose.position.z += (size[2] + height) / 2 + self.place_clearance
            ok, message = self._run_task(obj.id, height, pose, plan_only, op, destination=query, footprint=obj.primitives[0].dimensions[:2])
            if query in BIN_TARGETS:
                return ok, message
            pos = pose.pose.position
            return ok, f"{query} release target ({pos.x:.3f}, {pos.y:.3f}, {pos.z:.3f}) m: {message}"
        if attached:
            return False, "Object attached. Place it first."
        if op in ("open", "close", "home") and not query:
            return self._run_task(op, 0.05, None, plan_only, op)
        if op == "hold" and query:
            found, err = self._locate(query)
            if not found:
                return False, err
            obj_id, _, size = found
            return self._run_task(obj_id, size[2], None, plan_only, op)
        return False, "Unknown skill"

    # ---------- MTC ----------
    def _bin_points(self):
        # The fixed Isaac overhead camera has translation (.5, 0, 1.5)
        # and a 180 degree rotation around X relative to world.
        cloud = self.raw_depth.after(self.get_clock().now().nanoseconds, 10.)
        if cloud is None:
            raise ValueError("No fresh overhead depth cloud to check the bin.")
        xyz = read_points_numpy(cloud, field_names=["x", "y", "z"]).reshape(-1, 3)
        return xyz * [1., -1., -1.] + [.5, 0., 1.5]

    def _at_bin_view(self):
        """Recognize the raised retreat pose left by a discarded partial clear."""
        req = GetPositionFK.Request(fk_link_names=[self.hand_frame])
        req.header.frame_id = "world"
        req.robot_state.is_diff = True
        fk, _ = self._call(self.fk_client, req, 4.)
        if not fk or fk.error_code.val != MoveItErrorCodes.SUCCESS or not fk.pose_stamped:
            return False
        point = fk.pose_stamped[0].pose.position
        return .28 <= point.z <= .36 and math.dist((point.x, point.y), BIN_VIEW_XY) <= .025

    def _run_task(self, obj_id, obj_height, place_pose, plan_only, op="transfer", learned=None,
                  destination=None, footprint=None, random_drop=False, clear_step=None):
        if (op in ("hold", "transfer") and learned is None and self.use_detection
                and self.get_parameter("use_sim_time").value):
            # Read actual attachment and joint state even for a hypothetical preview.
            held, joints = self._learned_hand(plan_only=True)
            self._refresh_grasp_map(held, joints)
        bin_drop = destination in BIN_TARGETS
        height = BIN_HEIGHT
        note = ""
        if random_drop and not (bin_drop and self.use_detection):
            return False, "Randomized VLA placement requires bin depth data."
        if bin_drop and self.use_detection:
            try:
                points = self._bin_points()
                if obj_id == "purple_block":
                    # Keep the measured local axes paired with their lengths.
                    # A half turn by GeneratePlacePose preserves the footprint.
                    for quarter_turn in (False, True):
                        dimensions = footprint[::-1] if quarter_turn else footprint
                        try:
                            targets = free_bin_targets(points, destination, dimensions, obj_id, randomize=random_drop)
                        except ValueError:
                            if quarter_turn:
                                raise
                            continue
                        angle = math.pi / 4 if quarter_turn else 0.
                        q = place_pose.pose.orientation
                        q.x, q.y, q.z, q.w = 0., 0., math.sin(angle), math.cos(angle)
                        break
                else:
                    targets = free_bin_targets(points, destination, footprint, obj_id, randomize=random_drop)
            except ValueError as exc:
                # A random layout can leave no usable patch for the next object.
                # No motion has started for this pick. Discard the partial clear.
                if clear_step == 1 and isinstance(exc, NoBinSpace):
                    raise
                if clear_step is not None and isinstance(exc, NoBinSpace):
                    return False, f"{exc} No movement requested."
                return False, str(exc)
        else:
            targets = [None]

        # A failed clear can leave the arm at the same raised observation pose
        # used between picks. Connect from there with normal collision checks.
        from_view = clear_step == 1 and learned is not None and learned[3] is None and self._at_bin_view()
        if from_view:
            self.get_logger().info("Planning first pick directly from the raised bin view.")
        deadline = time.monotonic() + self.planning_timeout
        for target in targets:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            pose = copy.deepcopy(place_pose)
            if target is not None:
                x, y, height = target
                pos = pose.pose.position
                pos.x, pos.y = x, y
                pos.z += height - BIN_HEIGHT
                note = f"Free drop point ({x:.3f}, {y:.3f}, {pos.z:.3f}) m. "
                self.get_logger().info(note)
            # Only a planning failure returns None. Never retry execution,
            # even if the controller timed out or returned an error.
            result = self._plan_task(obj_id, obj_height, pose, plan_only, op, learned,
                                     bin_drop, height, remaining,
                                     recording_transfer=clear_step is not None or (random_drop and obj_id == "purple_block"),
                                     clear_step=clear_step, from_view=from_view)
            if result is not None:
                ok, message = result
                return ok, note + message
        return False, (f"{NO_PLAN} (planning budget {self.planning_timeout:g}s). "
                       "No movement requested. Check /tmp/pick-task.log for rejected paths.")

    def _plan_task(self, obj_id, obj_height, place_pose, plan_only, op, learned, bin_drop,
                   bin_height, remaining, *, resume=False, recording_transfer=False, clear_step=None, from_view=False):
        # Same structure as the MTC C++ pick-and-place tutorial, built from basic stages
        # so every motion uses our velocity scaling.
        INTERFACE = core.Stage.PropertyInitializerSource.INTERFACE
        task = core.Task()
        task.name = f"pick {obj_id}"
        task.properties["timeout"] = remaining
        task.loadRobotModel(self.mtc_node)

        pipeline = core.PipelinePlanner(self.mtc_node, "ompl", "RRTConnectkConfigDefault")
        if clear_step is not None:
            pipeline.max_velocity_scaling_factor = .30
            pipeline.max_acceleration_scaling_factor = .25
        else:
            # Preserve the slower cap for standalone purple-block recordings.
            limit = .12 if recording_transfer else 1.
            pipeline.max_velocity_scaling_factor = min(self.velocity_scaling, limit)
            pipeline.max_acceleration_scaling_factor = min(self.acceleration_scaling, limit)
        joint_planner = core.JointInterpolationPlanner()
        joint_planner.max_velocity_scaling_factor = self.velocity_scaling
        joint_planner.max_acceleration_scaling_factor = self.acceleration_scaling
        # Only table clears use faster fingers. Arm lifts still use joint_planner.
        gripper_planner = joint_planner
        if clear_step is not None:
            gripper_planner = core.JointInterpolationPlanner()
            gripper_planner.max_velocity_scaling_factor = .80
            gripper_planner.max_acceleration_scaling_factor = .60
        cartesian = core.CartesianPath()
        cartesian.max_velocity_scaling_factor = self.velocity_scaling
        cartesian.max_acceleration_scaling_factor = self.acceleration_scaling
        cartesian.step_size = 0.01

        hand_frame = PoseStamped()
        hand_frame.header.frame_id = self.hand_frame
        # TCP used for grasping: pad centre (towards the flange), flipped so the
        # generated grasp frame's z (object up) points back along the gripper
        # grasp_tcp is at the fingertip ends. Put it grasp_depth below the object centre so
        # the pads cover the middle, but keep the closed fingertips (which reach ~1.3 cm past
        # grasp_tcp) fingertip_clearance above the object's bottom, i.e. off the floor/support.
        tcp_below_centre = min(self.grasp_depth, obj_height / 2.0 - self.fingertip_clearance)
        grasp_frame = copy.deepcopy(hand_frame)
        grasp_frame.pose.position.z = -tcp_below_centre
        # 180° about x (ROS 2 messages default to w=1, which would make this a 90° turn)
        grasp_frame.pose.orientation.x = 1.0
        grasp_frame.pose.orientation.w = 0.0

        def world_dir(z):
            v = Vector3Stamped()
            v.header.frame_id = "world"
            v.vector.z = z
            return v

        def move_relative(name, z, dist, solver=cartesian, *, direction=None):
            stage = stages.MoveRelative(name, solver)
            stage.group = self.arm
            stage.ik_frame = hand_frame
            stage.min_distance, stage.max_distance = dist
            stage.setDirection(world_dir(z) if direction is None else direction)
            return stage

        def gripper(name, goal):
            stage = stages.MoveTo(name, gripper_planner)
            stage.group = "gripper"
            stage.setGoal(goal)
            return stage

        def connect(name):
            # The gripper is planned here too: on real/sim hardware it is never exactly at its
            # named pose (e.g. 0.001 rad), and Connect requires every joint it does *not* plan
            # to match within 1e-4 between the two sides.
            stage = stages.Connect(name, [(self.arm, pipeline), ("gripper", gripper_planner)])
            # (default merge_mode WAYPOINTS; setting SEQUENTIAL from Python breaks init in MTC 0.1.8)
            return stage

        current = stages.CurrentState("current")
        task.add(current)
        retrieval = False
        if learned:
            candidates, boxes, held, clearance_goal, retrieval, pregrasp = learned
        self._isaac_contacts(task, boxes if learned else (),
                             obj_id if op in ("hold", "transfer", "place") else None)
        settle_ball = retrieval and obj_id in ("orange_sphere", "orange_ball")
        if retrieval:
            existing, err = self._scene_objects()
            if existing is None:
                raise RuntimeError(err)
            if "green_bin_please" in existing:
                cleanup = stages.ModifyPlanningScene("replace duplicate bin proxy")
                cleanup.removeObject("green_bin_please")
                task.add(cleanup)
        elif self.use_detection or bin_drop:
            reserve = stages.ModifyPlanningScene("protect bin and contents")
            reserve.addObject(bin_obstacle(bin_height))
            task.add(reserve)
        if learned:
            if held and not plan_only:
                raise ValueError("Cannot execute a hypothetical empty-hand plan.")
            for name in held:
                detach = stages.ModifyPlanningScene("preview empty hand")
                detach.detachObject(name, self.hand_frame)
                task.add(detach)
                remove = stages.ModifyPlanningScene("exclude held object in preview")
                remove.removeObject(name)
                task.add(remove)
            scene = stages.ModifyPlanningScene("detected boxes")
            for box in boxes:
                scene.addObject(box)
            task.add(scene)
        if op in ("open", "close"):
            task.add(gripper(op, op))
        if op in ("hold", "transfer", "place"):
            # The camera also sees the object, the target and the floor as Octomap voxels.
            # Only the hand and the object may touch them; the arm links keep avoiding them.
            allow = stages.ModifyPlanningScene("allow hand/object vs octomap")
            allow.allowCollisions(OCTOMAP, self.hand_links + [obj_id], True)
            if op == "place":
                # Connect needs matching scenes on both sides. Generate the
                # release from the updated bin height and collision rules.
                place_gen = stages.GeneratePlacePose("generate place pose")
                place_gen.setMonitoredStage(allow)
            task.add(allow)

        if op in ("hold", "transfer"):
            # MTC takes ownership on add(), after which the Python handle is unusable,
            # so generators get their monitored stage before that stage is added.
            opening = ({"robotiq_85_left_knuckle_joint": pregrasp}
                       if learned and candidates is not None else "open")
            open_hand = gripper("open hand", opening)
            if learned and candidates is not None:
                grasps = core.Alternatives("GraspGenX candidates")
                for rank, tcp in enumerate(candidates, 1):
                    generator = stages.GeneratePose(f"GraspGenX TCP {rank}")
                    generator.pose = tcp
                    generator.setMonitoredStage(open_hand)
                    grasps.add(generator)
                grasp_frame = hand_frame
            elif learned and obj_id == "purple_block":
                # Only bin retrieval needs offset grasps to clear nearby objects.
                block = next(box for box in boxes if box.id == obj_id)
                grasps = core.Alternatives("cuboid grasp positions")
                for index, pose in enumerate(cuboid_grasps(block, centered=not retrieval)):
                    generator = stages.GeneratePose(f"cuboid grasp {index}")
                    generator.pose = pose
                    generator.setMonitoredStage(open_hand)
                    grasps.add(generator)
            else:
                grasps = stages.GenerateGraspPose("generate grasp pose")
                grasps.eef = self.eef
                grasps.object = obj_id
                grasps.angle_delta = math.pi / 2
                grasps.pregrasp = "open"
                grasps.grasp = "close"
                grasps.setMonitoredStage(open_hand)
            attach = stages.ModifyPlanningScene("attach object")
            attach.attachObject(obj_id, self.hand_frame)
            if op == "transfer":
                place_gen = stages.GeneratePlacePose("generate place pose")
                place_gen.setMonitoredStage(attach)
            task.add(open_hand)

            # Subsequent picks connect directly from the previous release retreat.
            if learned and not resume and clear_step in (None, 1) and not from_view:
                if clearance_goal is not None:
                    raise_arm = stages.MoveTo("clear tabletop", joint_planner)
                    raise_arm.group = self.arm
                    raise_arm.setGoal(clearance_goal)
                    task.add(raise_arm)
                ready = stages.MoveTo("prepare from home", pipeline)
                ready.group = self.arm
                ready.setGoal("home")
                task.add(ready)
            task.add(connect("move to pick"))

            pick = core.SerialContainer("pick object")
            approach = move_relative("approach", -1.0, (.06,.06) if learned and candidates is not None else self.approach)
            if learned and candidates is not None:
                direction = world_dir(1.)
                direction.header.frame_id = self.hand_frame
                approach.setDirection(direction)
            pick.add(approach)
            grasp_ik = stages.ComputeIK("grasp pose IK", grasps)
            grasp_ik.eef = self.eef
            grasp_ik.group = self.arm
            grasp_ik.ik_frame = grasp_frame
            grasp_ik.max_ik_solutions = 8
            grasp_ik.min_solution_distance = 1.0
            grasp_ik.properties.configureInitFrom(INTERFACE, ["target_pose"])
            pick.add(grasp_ik)

            allow_hand = stages.ModifyPlanningScene("allow hand vs object")
            allow_hand.allowCollisions(obj_id, self.hand_links, True)
            pick.add(allow_hand)
            # A full 0.7 rad squeeze ejects the 61 mm ball from the pads.
            goal = {"robotiq_85_left_knuckle_joint": .34} if obj_id in (
                "orange_ball", "orange_sphere") else "close"
            pick.add(gripper("close hand", goal))
            pick.add(attach)
            pick.add(move_relative("lift", 1.0, (.11, .15) if retrieval else self.lift))
            task.add(pick)

        if op in ("place", "transfer"):
            connection = connect("move to place")
            if op == "place":
                connection.timeout = min(self.place_connect_timeout, remaining)
            task.add(connection)

            place = core.SerialContainer("place object")
            # Plan backwards from the release pose so OMPL connects above the surface.
            if settle_ball:
                descent = core.CartesianPath()
                descent.max_velocity_scaling_factor = self.velocity_scaling * .4
                descent.max_acceleration_scaling_factor = self.acceleration_scaling * .4
                descent.step_size = .005
                place.add(move_relative("lower sphere to table", -1., (.04, .06), descent))
            elif op == "place":
                place.add(move_relative("lower to place", -1.0, self.approach))
            place_gen.object = obj_id
            place_gen.pose = place_pose
            place_ik = stages.ComputeIK("place pose IK", place_gen)
            place_ik.eef = self.eef
            place_ik.group = self.arm
            # GeneratePlacePose yields the object's target pose, so solve IK for the attached object
            object_frame = PoseStamped()
            object_frame.header.frame_id = obj_id
            place_ik.ik_frame = object_frame
            place_ik.max_ik_solutions = 6 if op == "place" else 2
            place_ik.properties.configureInitFrom(INTERFACE, ["target_pose"])
            place.add(place_ik)
            place.add(gripper("release", "open"))
            if not self.get_parameter("use_sim_time").value:
                forbid = stages.ModifyPlanningScene("forbid hand vs object")
                forbid.allowCollisions(obj_id, self.hand_links, False)
                place.add(forbid)
            detach = stages.ModifyPlanningScene("detach object")
            detach.detachObject(obj_id, self.hand_frame)
            place.add(detach)
            if bin_drop:
                # Isaac applies gravity. MoveIt would leave a phantom obstacle
                # at release height. Keep the reserved bin volume instead.
                drop = stages.ModifyPlanningScene("drop into protected bin")
                drop.removeObject(obj_id)
                place.add(drop)
            # Lift clear of the bin before the next depth scan and transit.
            retreat = self.lift
            intermediate = clear_step is not None and clear_step < len(ISAAC_SIZES)
            if intermediate:
                retreat = (min(self.lift[1], max(.14, self.lift[0])), self.lift[1])
            place.add(move_relative("retreat", 1.0, retreat))
            if intermediate:
                direction, limits = bin_view_retreat(place_pose.pose.position)
                place.add(move_relative("clear overhead bin view", 0., limits, direction=direction))
            task.add(place)

        # At Isaac startup the fingers sit beside the bin. Use the same
        # collision-checked lift as a pick before rotating towards home.
        if op == "home" and self.use_detection and self.get_parameter("use_sim_time").value:
            held, joints = self._learned_hand(plan_only=True)
            if held:
                raise RuntimeError("Cannot return home with an attached object.")
            clearance = self._clearance_goal(joints)
            if clearance is not None:
                lift = stages.MoveTo("clear tabletop for home", joint_planner)
                lift.group = self.arm
                lift.setGoal(clearance)
                task.add(lift)

        if op == "home" or (op == "transfer" and clear_step in (None, len(ISAAC_SIZES))):
            home = stages.MoveTo("return home", pipeline)
            home.group = self.arm
            home.setGoal("home")
            task.add(home)

        self.task = task  # keeps the planners alive and the solution visible in RViz
        try:
            planned = task.plan(max_solutions=1)  # Stop at the first complete validated solution.
        except Exception as e:  # noqa: BLE001 - MTC raises InitStageError with useful text
            return False, f"task setup failed: {e}"
        if not planned or not task.solutions:
            return None
        solution = task.solutions[0]
        task.publish(solution)
        trajectory = solution.toMsg()
        if settle_ball:
            add_release_pause(trajectory)
        if resume:
            # Return a validated replacement only. The outer call owns execution.
            return True, trajectory
        staged = learned and candidates is not None and op == "transfer"
        index = approach_index(trajectory) if staged else None
        if plan_only:
            detail = " (wrist checkpoint available)" if index is not None else ""
            return True, "planned, not executed" + detail
        if learned:
            self._learned_hand(False)
        note = ""
        if index is not None:
            def replan(candidate):
                refined = ([candidate], boxes, [], None, retrieval, pregrasp)
                return self._plan_task(obj_id, obj_height, place_pose, True, op, refined,
                                       bin_drop, bin_height, min(remaining, 30.), resume=True)

            target = next(box for box in boxes if box.id == obj_id)
            ok, note = self._staged_transfer(trajectory, index, target, pregrasp, replan)
            if not ok:
                return False, note
        else:
            ok, msg = self._execute(trajectory, recover_transfer=recording_transfer)
        if staged and ok:
            return True, note + "GraspGenX trajectory completed. Physical placement unverified."
        return (True, f"{op} trajectory completed") if ok and op != "transfer" else (ok, msg)

    def _check_pause(self, approach, opening):
        # Controller success can precede the final MoveIt feedback update.
        # Re-read state only. Never replay the prefix or relax the tolerances.
        expected = dict(zip(approach.joint_names, approach.points[0].positions, strict=True))
        expected[KNUCKLE] = opening
        deadline = time.monotonic() + 2.
        consecutive = 0
        last_error = "state did not stabilize"
        while True:
            held, joints = self._learned_hand(plan_only=True)
            if held:
                raise RuntimeError(f"Unexpected pre-grasp attachment: {held}")
            errors = []
            for name, target in expected.items():
                actual = joints.get(name, math.nan)
                limit = .025 if name == KNUCKLE else .015
                if not math.isfinite(actual) or not math.isfinite(target):
                    raise RuntimeError(f"Missing or invalid pre-grasp joint: {name}")
                if abs(actual - target) >= limit:
                    errors.append(f"{name} measured {actual:.4f}, expected {target:.4f} (limit {limit} rad)")
            if errors:
                if consecutive or last_error == "state did not stabilize":
                    self.get_logger().info("Waiting for pre-grasp feedback: " + ", ".join(errors))
                last_error = ", ".join(errors)
                consecutive = 0
            else:
                consecutive += 1
                if consecutive == 2:
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Pre-grasp state did not settle: {last_error}. Check the arm.")
            time.sleep(.10)

    def _staged_transfer(self, trajectory, index, target, opening, replan):
        # Execute only the already planned prefix. Keep the original checked
        # approach and all later scene transitions intact as the fallback.
        approach = trajectory.sub_trajectory[index].trajectory.joint_trajectory
        prefix = copy.copy(trajectory)
        prefix.sub_trajectory = trajectory.sub_trajectory[:index]
        prefix.sub_solution = []
        ok, msg = self._execute(prefix)
        if not ok:
            return False, "Pre-grasp motion failed: " + msg
        self.get_logger().info("Paused before approach. Checking optional wrist depth.")
        self._check_pause(approach, opening)
        suffix = copy.copy(trajectory)
        suffix.sub_trajectory = trajectory.sub_trajectory[index:]
        suffix.sub_solution = []
        try:
            from wrist_refinement import capture_closeup
            shift = capture_closeup(target_bounds(target), self.get_clock().now().nanoseconds)
        except (ImportError, RuntimeError, ValueError, TimeoutError) as exc:
            self.get_logger().info(f"Wrist estimate unavailable ({exc}). Keeping overhead grasp.")
            shift = None
        note = "Overhead grasp retained. "
        if shift is not None and .0005 <= math.hypot(*shift) <= .003:
            req = GetPositionFK.Request(fk_link_names=[self.hand_frame])
            req.header.frame_id = "world"
            req.robot_state.is_diff = True
            req.robot_state.joint_state.name = list(approach.joint_names)
            req.robot_state.joint_state.position = list(approach.points[-1].positions)
            fk, _ = self._call(self.fk_client, req, 4.)
            if fk and fk.error_code.val == MoveItErrorCodes.SUCCESS and fk.pose_stamped:
                tcp = fk.pose_stamped[0]
                tcp.pose.position.x += float(shift[0])
                tcp.pose.position.y += float(shift[1])
                replacement = replan(tcp)
                if replacement and replacement[0]:
                    suffix = replacement[1]
                    note = f"Wrist refinement ({shift[0]*1000:+.2f}, {shift[1]*1000:+.2f}) mm. "
                else:
                    self.get_logger().info("Refined plan rejected. Keeping overhead grasp.")
        self._check_pause(approach, opening)
        self.get_logger().info(note)
        ok, msg = self._execute(suffix)
        return ok, note if ok else "After pre-grasp pause: " + msg

    def _recover_transfer(self):
        """After a confirmed cancellation, plan one new home motion with fresh depth."""
        names = ("shoulder_pan_joint", "shoulder_lift_joint", "elbow_joint",
                 "wrist_1_joint", "wrist_2_joint", "wrist_3_joint")
        self._learned_hand(False)
        reader = rclpy.create_node("transfer_recovery_feedback")
        try:
            feedback = deque(maxlen=1)
            reader.create_subscription(JointState, "/joint_states", lambda msg: feedback.append(msg),
                                       qos_profile_sensor_data)
            deadline = time.monotonic() + 5.
            previous_stamp = None
            low = high = None
            while time.monotonic() < deadline:
                rclpy.spin_once(reader, timeout_sec=.2)
                if not self.guard_session or active_guard() != self.guard_session:
                    raise RuntimeError("Lost Isaac guard during transfer recovery.")
                if not feedback:
                    continue
                msg = feedback.pop()
                stamp = Time.from_msg(msg.header.stamp).nanoseconds
                positions = dict(zip(msg.name, msg.position))
                if not abs(positions.get(KNUCKLE, math.inf)) < .02:
                    raise RuntimeError("Gripper is not open after cancellation. Reset Isaac before resuming.")
                sample = np.array([positions.get(k, math.nan) for k in names])
                if not np.isfinite(sample).all():
                    raise RuntimeError("Missing or invalid arm feedback after cancellation.")
                if previous_stamp is not None and stamp < previous_stamp:
                    raise RuntimeError("Isaac clock went backwards during recovery.")
                if stamp == previous_stamp:
                    continue
                # Braking can outlast the cancellation result. Require a full
                # stationary window after the last movement or feedback gap.
                if previous_stamp is None or stamp - previous_stamp > 100_000_000:
                    low = high = sample
                    start = stamp
                else:
                    low, high = np.minimum(low, sample), np.maximum(high, sample)
                    if np.any(high - low >= .003):
                        low = high = sample
                        start = stamp
                previous_stamp = stamp
                if stamp - start >= 250_000_000:
                    break
            else:
                raise RuntimeError("No fresh stationary feedback after cancellation.")
        finally:
            reader.destroy_node()
        held, current = self._learned_hand(False)
        self._refresh_grasp_map(held, current)
        self._learned_hand(False)
        # A failed home plan must never be classified as a retryable pick failure.
        ok, reason = self._run_task("home", 0., None, False, op="home")
        if not ok:
            self.get_logger().error(f"Transfer recovery stopped: {reason}")
            return False, "Transfer recovery failed. Check Isaac before continuing."
        self._learned_hand(False)
        return False, "Transfer plan invalidated. Returned home with empty gripper."

    def _execute(self, solution_msg, monitor=None, *, recover_transfer=False):
        # MoveIt's time parametrization can repeat the last waypoint when a motion lasts an exact
        # multiple of its 0.1 s sample time (e.g. the gripper's 7.5 s close). The joint trajectory
        # controller rejects any trajectory whose times are not strictly increasing, so drop those.
        for sub in solution_msg.sub_trajectory:
            points, last = [], -1.0
            for point in sub.trajectory.joint_trajectory.points:
                t = point.time_from_start.sec + point.time_from_start.nanosec * 1e-9
                if t > last:
                    points.append(point)
                    last = t
            sub.trajectory.joint_trajectory.points = points

        if not self.execute_client.wait_for_server(timeout_sec=5.0):
            return False, "/execute_task_solution is not available (restart MoveIt after this module)"
        done = threading.Event()
        outcome = {}

        def on_result(future):
            outcome["code"] = future.result().result.error_code.val
            done.set()

        def on_goal(future):
            handle = future.result()
            if not handle.accepted:
                outcome["code"] = None
                done.set()
                return
            outcome["handle"] = handle
            if outcome.get("abort"):
                handle.cancel_goal_async()
            handle.get_result_async().add_done_callback(on_result)

        session = self.guard_session
        if session and active_guard() != session:
            return False, "Isaac wall guard stopped or stale. Check the scene."
        goal = ExecuteTaskSolution.Goal(solution=solution_msg)
        self.execute_client.send_goal_async(goal).add_done_callback(on_goal)
        deadline = time.monotonic() + 600.
        while not done.wait(.1):
            observed = active_guard() if session else None
            if session and observed != session:
                reason = f"Isaac wall guard unavailable or changed (expected PID {session}, observed {observed})"
            elif time.monotonic() >= deadline:
                reason = "MoveIt execution timed out after 600 seconds"
            elif monitor and not monitor.ready():
                reason = "Execution monitor no longer ready"
            else:
                continue
            self.get_logger().error(reason)
            outcome["abort"] = True
            if "handle" in outcome:
                outcome["handle"].cancel_goal_async()
            return False, f"{reason}. Check Isaac before retrying."
        if session and active_guard() != session:
            return False, "Wall guard lost during execution. Check Isaac before retrying."
        code = outcome.get("code")
        if code is None:
            return False, "move_group rejected the solution"
        if (recover_transfer and session and not outcome.get("abort")
                and code == MoveItErrorCodes.MOTION_PLAN_INVALIDATED_BY_ENVIRONMENT_CHANGE):
            self.get_logger().warning("Transfer path invalidated. Checking for an empty-hand return home.")
            return self._recover_transfer()
        if code != MoveItErrorCodes.SUCCESS:
            return False, f"execution failed with MoveIt error code {code}"
        return True, "picked and placed"


def main():
    rclcpp.init(sys.argv)
    mtc_node = rclcpp.Node("pick_place_mtc")
    rclpy.init(args=sys.argv)
    node = PickPlaceNode(mtc_node)
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
        rclcpp.shutdown()


if __name__ == "__main__":
    main()
