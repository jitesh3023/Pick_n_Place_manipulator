"""Read-only grasp screening in an isolated MoveIt scene."""
from collections import Counter, deque
from grasp_geometry import opening_angle, required_opening, support_height
from time import monotonic
from tempfile import NamedTemporaryFile

import re
import numpy as np
import rclpy
from ament_index_python.packages import get_package_share_path
from geometry_msgs.msg import Pose
from moveit.core.collision_detection import CollisionRequest, CollisionResult
from moveit.core.planning_scene import PlanningScene
from moveit.core.robot_model import RobotModel
from moveit.core.robot_state import RobotState
from moveit_msgs.msg import CollisionObject, PlanningSceneComponents as Parts
from moveit_msgs.srv import GetPlanningScene, GetPositionIK
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import QoSProfile, DurabilityPolicy
import PyKDL
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String

GROUP = 'ur_manipulator'
TCP = 'grasp_tcp'


class Validator:
    def __init__(self):
        self.node = rclpy.create_node('grasp_checks')
        self.executor = SingleThreadedExecutor()
        self.executor.add_node(self.node)
        self.snapshot = self.node.create_client(GetPlanningScene, '/get_planning_scene')
        self.ik = self.node.create_client(GetPositionIK, '/compute_ik')
        self.boxes = deque(maxlen=8)
        self.node.create_subscription(CollisionObject, '/object_detector/grasp_box',
                                      lambda msg: self.boxes.append(msg), 8)
        self.xml = None
        self.model = None
        self.node.create_subscription(String, '/robot_description',
            lambda msg: setattr(self, 'xml', msg.data),
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))

    def close(self):
        self.executor.shutdown()
        self.node.destroy_node()

    def call(self, client, request):
        if not client.wait_for_service(timeout_sec=4.):
            raise RuntimeError(f'{client.srv_name} unavailable')
        future = client.call_async(request)
        self.executor.spin_until_future_complete(future, timeout_sec=3.)
        if not future.done():
            future.cancel()
            if client is self.ik:
                raise TimeoutError("IK service timed out")
            raise RuntimeError(f'{client.srv_name} timed out')
        return future.result()

    def prepare(self, xyz=None):
        req = GetPlanningScene.Request()
        req.components.components = (Parts.ROBOT_STATE | Parts.ROBOT_STATE_ATTACHED_OBJECTS |
                                     Parts.WORLD_OBJECT_GEOMETRY | Parts.OCTOMAP)
        snapshot = self.call(self.snapshot, req).scene
        if self.model is None:
            if not self.xml:
                self.executor.spin_once(timeout_sec=2.)
            if not self.xml:
                raise RuntimeError('Missing robot description')
            config = get_package_share_path('ur5e_robotiq_moveit_config') / 'config'
            with NamedTemporaryFile(mode='w', suffix='.urdf') as urdf:
                urdf.write(self.xml)
                urdf.flush()
                self.model = RobotModel(urdf.name, str(config / 'ur5e_robotiq.srdf'))
        self.scene = PlanningScene(self.model)
        # MoveIt Python can reuse world objects across PlanningScene instances.
        # Rebuild this private copy from the current snapshot on every request.
        self.scene.remove_all_collision_objects()
        in_bin = False
        if xyz is not None:
            x, y, _ = np.median(xyz, axis=0)
            if abs(x-.55) < .16 and abs(y-.37) < .11:
                in_bin = True
                # Screen against live voxels inside the bin. MTC checks the
                # open bin geometry and remaining contents again before motion.
                if not snapshot.world.octomap.octomap.data:
                    raise RuntimeError("No depth map for bin retrieval")
                def proxy(obj):
                    pos = obj.pose.position
                    return obj.id in ("green_bin", "green_bin_please") or (
                        obj.id in ("purple_block", "orange_sphere", "red_cube", "blue_cube", "yellow_cylinder")
                        and np.hypot(pos.x-x, pos.y-y) < .025)
                snapshot.world.collision_objects = [
                    obj for obj in snapshot.world.collision_objects if not proxy(obj)]
        self.scene.process_planning_scene_world(snapshot.world)
        table = CollisionObject(id='preview_table')
        table.header.frame_id = 'world'
        table.pose.position.x = .44
        table.pose.position.z = -.0235
        table.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[1.32, 1.02, .045])]
        table.primitive_poses = [Pose()]
        self.scene.apply_collision_object(table)
        if in_bin:
            # Match the physical walls used by retrieval_bin, with distinct
            # names so the rejection log identifies the obstructing side.
            for name, x, y, width, depth in (
                    ("left", .385, .37, .01, .24), ("right", .715, .37, .01, .24),
                    ("front", .55, .255, .32, .01), ("back", .55, .485, .32, .01)):
                wall = CollisionObject(id="bin_wall_" + name)
                wall.header.frame_id = "world"
                wall.pose.position.x, wall.pose.position.y, wall.pose.position.z = x, y, .0475
                wall.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[width, depth, .095])]
                wall.primitive_poses = [Pose()]
                self.scene.apply_collision_object(wall)
        # The private screening scene does not inherit MTC task stages.
        self.contact_matrix = self.scene.allowed_collision_matrix
        self.hand_links = set()
        if any(info.node_name == "ur5e_robotiq_system" for info in
               self.node.get_publishers_info_by_topic("/isaac_joint_commands")):
            self.hand_links = set(re.findall(r'<link\s+name="(robotiq_85_[^"]+)"', self.xml))
            targets = {"<octomap>", "green_bin", "green_bin_please",
                       "bin_wall_left", "bin_wall_right", "bin_wall_front", "bin_wall_back"}
            targets.update(o.id for o in snapshot.world.collision_objects
                           if o.type.db == "ur5e_detector")
            for name in targets:
                self.allow_hand(name)
        self.state = RobotState(self.model)
        self.state.set_to_default_values()
        self.names = self.model.get_joint_model_group(GROUP).active_joint_model_names
        self.current = self.positions(snapshot.robot_state.joint_state)
        held = [a.object.id for a in snapshot.robot_state.attached_collision_objects]
        if held:
            self.node.get_logger().warn(f'Live attachments {held}. Hypothetical empty gripper preview only.')

    def allow_hand(self, name):
        if not name or name in ("table", "preview_table", "floor", "workbench", "tabletop"):
            return
        if name.endswith("_link") or name.startswith("base_link"):
            return
        for link in self.hand_links:
            self.contact_matrix.set_entry(link, name, True)

    def positions(self, joints):
        values = dict(zip(joints.name, joints.position))
        return np.array([values[name] for name in self.names])

    def set_opening(self, gap):
        def set_angle(angle):
            self.state.set_joint_group_active_positions("gripper", np.array([angle]))
            self.state.update()

        if not hasattr(self, "separations"):
            self.separations = []
            for step in range(61):
                set_angle(step * .005)
                left, right = [self.state.get_global_link_transform(
                    f"robotiq_85_{side}_finger_tip_link")[:3, 3] for side in ("left", "right")]
                self.separations.append(np.linalg.norm(left - right))
        angle = opening_angle(gap, self.separations)
        set_angle(angle)
        return angle

    def check(self, pose, deadline, *, path=None):
        req = GetPositionIK.Request()
        ik = req.ik_request
        ik.group_name, ik.ik_link_name = GROUP, TCP
        ik.pose_stamped.header.frame_id = 'world'
        target = ik.pose_stamped.pose
        rot = PyKDL.Rotation(*pose[:3, :3].flatten().tolist())
        q = target.orientation
        q.x, q.y, q.z, q.w = rot.GetQuaternion()
        ik.timeout.nanosec = 50000000
        # The service only solves IK. Check collisions locally with open fingers.
        ik.robot_state.is_diff = True
        ik.robot_state.joint_state.name = self.names
        seed = self.current
        clearance, travel = .05, 0.
        collision = CollisionRequest()
        collision.distance = True
        collision.verbose = True
        # Base and TCP axes coincide. Approach 60 mm and retrace the same
        # checked states in reverse for an empty-gripper retreat.
        points = path if path is not None else [pose[:3, 3] + offset * pose[:3, 2]
                                                for offset in np.linspace(.090, .150, 13)]
        for index, xyz in enumerate(points):
            target.position.x, target.position.y, target.position.z = xyz.tolist()
            ik.robot_state.joint_state.position = seed.tolist()
            if monotonic() >= deadline:
                return 'screening deadline'
            try:
                result = self.call(self.ik, req)
            except TimeoutError:
                # Discard the entire pose even if earlier waypoints passed.
                return 'IK timeout'
            if result.error_code.val != 1:
                return 'IK'
            joints = self.positions(result.solution.joint_state)
            delta = joints - seed
            if index and np.max(np.abs(delta)) > .25:
                return 'joint jump'
            travel += np.linalg.norm(delta)
            seed = joints
            self.state.set_joint_group_positions(GROUP, joints)
            self.state.update()
            actual = self.state.get_global_link_transform(TCP)
            if (np.linalg.norm(actual[:3, 3] - xyz) > .001 or
                    (rot.Inverse() * PyKDL.Rotation(*actual[:3, :3].flatten().tolist())).GetRotAngle()[0] > .01):
                return 'FK mismatch'
            res = CollisionResult()
            self.scene.check_collision(collision, res, self.state, self.contact_matrix)
            if res.collision:
                if path is not None:
                    return f"collision at waypoint {index+1}"
                return f"collision {5*(12-index)} mm before TCP"
            clearance = min(clearance, res.distance)
        return travel, clearance

    def add_target_box(self, header, deadline):
        # ROS may deliver the cloud before its matching geometry.
        until = min(deadline, monotonic() + 2.)
        while True:
            for box in reversed(self.boxes):
                if box.header == header:
                    if len(box.primitives) != 1 or box.primitives[0].type != SolidPrimitive.BOX:
                        raise ValueError("Invalid tabletop grasp box")
                    if self.scene.apply_collision_object(box) is False:
                        raise RuntimeError("Could not add target to grasp screening scene")
                    self.allow_hand(box.id)
                    return
            remaining = until - monotonic()
            if remaining <= 0:
                raise RuntimeError("No matching tabletop grasp box. Check vision service.")
            self.executor.spin_once(timeout_sec=remaining)

    def rank(self, candidates, deadline, xyz=None, *, table_header=None):
        self.prepare(xyz)
        if table_header is not None:
            self.add_target_box(table_header, deadline)
        accepted, rejected = [], Counter()
        for pose, score in candidates:
            if monotonic() >= deadline:
                self.node.get_logger().warning("Screening budget reached, returning completed grasps")
                break
            gap = required_opening(pose, xyz) if xyz is not None else .085
            if gap is None:
                rejected["insufficient aperture"] += 1
                continue
            angle = self.set_opening(gap) if xyz is not None else 0.
            result = self.check(pose, deadline)
            # Recheck the entire approach at full opening if a tight gap
            # collides on the table. Keep the table collision check.
            if (isinstance(result, str) and result.startswith("collision") and gap < .085
                    and xyz is not None and support_height(xyz) == 0 and monotonic() < deadline):
                gap = .085
                angle = self.set_opening(gap)
                result = self.check(pose, deadline)
            if isinstance(result, str):
                rejected[result] += 1
                continue
            travel, clearance = result
            priority = score - .025 * travel + 2 * clearance
            accepted.append((pose, priority, angle, gap))
        self.node.get_logger().info(f'{len(accepted)} passed, rejected {dict(rejected)}')
        if not accepted:
            return []
        accepted.sort(key=lambda item: -item[1])
        # In clutter prefer the narrowest feasible span, then the best score.
        winner = min(accepted, key=lambda item: item[3]) if xyz is not None and support_height(xyz) > 0 else accepted[0]
        self.pregrasp_angle, gap = winner[2:]
        self.node.get_logger().info(
            f"Pregrasp needs {gap*1000:.0f} mm, knuckle {self.pregrasp_angle:.3f} rad")
        return [(pose, score) for pose, score, angle, _ in accepted if angle == self.pregrasp_angle]
