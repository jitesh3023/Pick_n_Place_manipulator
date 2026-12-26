"""Isaac-only execution of a freshly reconstructed, bounded bin push."""
import json
from pathlib import Path
from types import SimpleNamespace
import time
import uuid

import numpy as np

from depth_inventory import clusters, check_visibility
from push_preview import side_path
from reposition import shift_options


class Monitor:
    def __init__(self, pid, bounds):
        if not pid:
            raise RuntimeError("No active Isaac guard")
        self.path = Path(f"/tmp/ur5e-push-{pid}.json")
        self.token = uuid.uuid4().hex
        self.bounds = bounds
        self.peak = self.duration = 0.

    def read(self):
        stamp, token, self.peak, self.duration = json.loads(self.path.with_suffix(".status").read_text())
        if not 0 <= time.monotonic()-stamp < 1.:
            raise RuntimeError("Stale Isaac push monitor")
        return token

    def failure(self, fallback):
        # A latched stop freezes the heartbeat. Only trust the final sample
        # for diagnostics and only if it belongs to this push.
        try:
            _, token, peak, duration = json.loads(self.path.with_suffix(".status").read_text())
            if token == self.token and peak > 7.:
                return (f"Isaac push force limit exceeded ({peak:.2f} N > 7.00 N, "
                        f"{duration:.3f} s contact). Restart Isaac before retrying. "
                        "Check /tmp/scene.log.")
        except (OSError, TypeError, ValueError):
            pass
        return f"{fallback} Last push feedback {self.peak:.2f} N. Check /tmp/scene.log."

    def refresh(self):
        tmp = self.path.with_suffix(".request")
        tmp.write_text(json.dumps(dict(token=self.token, stamp=time.monotonic(), bounds=self.bounds)))
        tmp.replace(self.path)

    def ready(self):
        try:
            if self.read() == self.token:
                self.refresh()
                return True
        except (OSError, ValueError, RuntimeError):
            pass
        return False

    def arm(self):
        if self.read() or self.path.exists():
            raise RuntimeError("Isaac push monitor busy")
        self.refresh()
        for _ in range(20):
            time.sleep(.05)
            if self.ready():
                return
        self.path.unlink(missing_ok=True)
        raise RuntimeError("Push monitor did not acknowledge request")


def reconstruct(world, data):
    check_visibility(world, "green bin")
    groups = clusters(world)
    bounds = np.asarray(data["bounds"], dtype=float)
    delta = np.asarray(data["delta"], dtype=float)
    if bounds.shape != (2, 3) or delta.shape != (2,) or not np.isfinite(delta).all():
        raise ValueError("Malformed reposition request")
    matches = [i for i, (area, lo, hi) in enumerate(groups) if area == "green bin"
               and np.max(abs(np.array([lo, hi])[:, :2]-bounds[:, :2])) < .004
               and abs(hi[2]-bounds[1, 2]) < .003]
    if len(matches) != 1:
        raise ValueError("Push target changed or ambiguous")
    i = matches[0]
    if not any(np.linalg.norm(d-delta) < .0001 for d, _, _ in shift_options(groups, i, short=data["mode"] == "top-drag")):
        raise ValueError("Push clearance changed")
    _, lo, hi = groups[i]
    pose, points, phases = side_path(groups, i, delta, data["mode"])
    if data["mode"] == "top-drag":
        # Require sampled flat support under both distal edges.
        for sign in (-1, 1):
            xy = points[0, :2]+sign*.009*pose[:2, 0]
            patch = world[(abs(world[:, :2]-xy) < .006).all(axis=1), 2]
            if len(patch) < 6 or not np.all(abs(patch-hi[2]) < .001):
                raise ValueError("Top surface not confirmed flat under both pads")
    return lo, hi, pose, points, phases


def run_push(node, data, plan_only, retrieval_bin):
    from geometry_msgs.msg import PoseStamped, Vector3Stamped
    from moveit.task_constructor import core, stages
    import PyKDL

    held, joints = node._learned_hand(False)
    if not node.guard_session:
        raise RuntimeError("Isaac wall guard required")
    node._refresh_grasp_map(held, joints)
    world = node._bin_points()
    lo, hi, pose, points, phases = reconstruct(world, data)
    delta = np.r_[data["delta"], 0.]
    lower = np.minimum(lo, lo+delta)
    lower[2] = .010
    monitor = Monitor(node.guard_session, [lower.tolist(), np.maximum(hi, hi+delta).tolist()])
    if not plan_only and monitor.read():
        raise RuntimeError("Push monitor busy")
    target = PoseStamped()
    target.pose.position.x, target.pose.position.y, target.pose.position.z = ((lo+hi)/2).tolist()
    target.pose.position.z = float((hi[2]+.01)/2)
    size = SimpleNamespace(x=hi[0]-lo[0], y=hi[1]-lo[1], z=hi[2]-.01)
    box = retrieval_bin(world, SimpleNamespace(pose=target, size=size))
    task = core.Task()
    task.name = "guarded bin reposition"
    task.properties["timeout"] = 40.
    task.loadRobotModel(node.mtc_node)
    pipe = core.PipelinePlanner(node.mtc_node, "ompl", "RRTConnectkConfigDefault")
    joint = core.JointInterpolationPlanner()
    cart = core.CartesianPath()
    cart.step_size = .001
    touch = core.CartesianPath()
    touch.step_size = .0005
    touch.max_velocity_scaling_factor = .004
    touch.max_acceleration_scaling_factor = .005
    for planner in (pipe, joint, cart):
        planner.max_velocity_scaling_factor = min(node.velocity_scaling, .05 if planner is cart else .2)
        planner.max_acceleration_scaling_factor = min(node.acceleration_scaling, .1)
    task.add(stages.CurrentState("current"))
    scene = stages.ModifyPlanningScene("bin and neighbours")
    existing, err = node._scene_objects()
    if existing is None:
        raise RuntimeError(err)
    if "green_bin_please" in existing:
        scene.removeObject("green_bin_please")
    scene.addObject(box)
    task.add(scene)

    def move(name, group, goal, planner, frame=None):
        stage = stages.MoveTo(name, planner)
        stage.properties["timeout"] = 8.
        stage.group = group
        if frame is not None:
            stage.ik_frame = frame
        stage.setGoal(goal)
        task.add(stage)

    clearance = node._clearance_goal(joints)
    if clearance:
        move("startup clearance", node.arm, clearance, joint)
    closed = data["mode"] in ("closed", "top-drag", "tilted")
    if closed:
        move("prepare fingers", "gripper", "close", joint)
    frame = PoseStamped()
    frame.header.frame_id = node.hand_frame
    goal = PoseStamped()
    goal.header.frame_id = "world"
    q = goal.pose.orientation
    q.x, q.y, q.z, q.w = PyKDL.Rotation(*pose[:3, :3].flatten().tolist()).GetQuaternion()
    goal.pose.position.x, goal.pose.position.y, goal.pose.position.z = points[0].tolist()
    move("above target", node.arm, goal, pipe, frame)
    tips = [f"robotiq_85_{side}_finger_tip_link" for side in ("left", "right")]

    def contact_window(enabled):
        # Inside the inspected bin, the explicit depth cells in retrieval_bin
        # still protect every neighbour, the floor and all four walls.
        stage = stages.ModifyPlanningScene("begin fingertip contact" if enabled else "end fingertip contact")
        stage.allowCollisions("<octomap>", tips, enabled)
        task.add(stage)

    last = points[0]
    for j, phase in enumerate(phases):
        if j+1 < len(phases) and phases[j+1] == phase:
            continue
        if phase == "approach":
            contact_window(True)
        vector = points[j]-last
        length = float(np.linalg.norm(vector))
        direction = Vector3Stamped()
        direction.header.frame_id = "world"
        direction.vector.x, direction.vector.y, direction.vector.z = (vector/length).tolist()
        stage = stages.MoveRelative(phase, cart if phase in ("descent", "lift") else touch)
        stage.group = node.arm
        stage.ik_frame = frame
        stage.min_distance = stage.max_distance = length
        stage.setDirection(direction)
        task.add(stage)
        last = points[j]
        if phase == "withdrawal":
            contact_window(False)
    if closed:
        move("release fingers", "gripper", "open", joint)
    move("return home", node.arm, "home", pipe)
    node.task = task
    if not task.plan(max_solutions=1) or not task.solutions:
        return False, "No complete reposition path. No movement requested."
    if plan_only:
        return True, "Complete reposition path planned. No motion requested."
    node._learned_hand(False)
    _, _, fresh_pose, fresh_points, _ = reconstruct(node._bin_points(), data)
    if (np.max(abs(fresh_pose-pose)) > .001 or
            np.linalg.norm(fresh_points[0]-points[0]) > .002 or
            abs(fresh_points[:, 2].min()-points[:, 2].min()) > .00025):
        raise RuntimeError("Contact surface changed while planning")
    solution = task.solutions[0].toMsg()
    monitor.arm()
    try:
        ok, message = node._execute(solution, monitor)
        if not ok:
            return False, monitor.failure(message)
        if not monitor.ready() or monitor.peak <= 0:
            return False, "No confirmed fingertip contact. Check the scene."
    finally:
        monitor.path.unlink(missing_ok=True)
    node._learned_hand(False)
    return True, f"Reposition trajectory completed. Peak {monitor.peak:.2f} N, contact {monitor.duration:.3f} s."
