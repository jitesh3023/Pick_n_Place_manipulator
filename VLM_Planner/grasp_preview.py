"""Preview GraspGenX candidates in Foxglove. No motion clients or robot commands."""
import json
import os
import time
from pathlib import Path

import numpy as np
import rclpy
import torch
from geometry_msgs.msg import Point, PoseArray
from rclpy.node import Node
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import PointCloud2, JointState
from sensor_msgs_py.point_cloud2 import read_points_numpy
from visualization_msgs.msg import Marker, MarkerArray

from grasp_validation import Validator
from grasp_geometry import approach_variants, refine_grasps, support_height

LAYERS = ("grasp_candidates", "grasp_candidates_valid", "grasp_selected")
GRIPPER = "robotiq_2f_85"


def ranked(poses, scores, limit=6):
    """Rank across diffusion batches and suppress near-identical symmetric grasps."""
    kept = []
    for idx in np.argsort(-scores):
        pose = poses[idx]
        if not np.isfinite(pose).all() or not np.isfinite(scores[idx]):
            continue
        if any(np.linalg.norm(pose[:3, 3] - other[:3, 3]) < .020
               and pose[:3, 2] @ other[:3, 2] > .965
               and abs(pose[:3, 0] @ other[:3, 0]) > .965 for other in kept):
            continue
        kept.append(pose)
        yield pose, float(scores[idx])
        if len(kept) == limit:
            break


def wireframe(config):
    # GraspGenX gripper frame in metres. X closes the jaws, +Z approaches.
    half_width = config["sweep_volume"]["extents"][0] / 2
    tip = config["fingertip"][2]
    palm = tip - config["sweep_volume"]["extents"][2] - .025
    a, b = (-half_width, 0., palm), (half_width, 0., palm)
    return [Point(x=x, y=y, z=z) for x,y,z in [
        (0.,0.,0.), (0.,0.,palm), a,b, a,(-half_width,0.,tip), b,(half_width,0.,tip)]]


def marker(header, pose, rank, points, layer):
    m = Marker(header=header, ns=layer, id=rank, type=Marker.LINE_LIST)
    t = pose[:3,3].tolist()
    m.pose.position = Point(x=t[0], y=t[1], z=t[2])
    q = Rotation.from_matrix(pose[:3,:3]).as_quat().tolist()
    m.pose.orientation.x, m.pose.orientation.y, m.pose.orientation.z, m.pose.orientation.w = q
    layer_index = LAYERS.index(layer)
    m.scale.x = (.0015, .003, .005)[layer_index]
    m.color.r, m.color.g, m.color.b = ((1., .55, .06), (.1, 1., .2), (.1, .4, 1.))[layer_index]
    m.color.a = .65 if layer_index == 0 else 1.
    m.points = points
    m.lifetime.sec = 4
    return m


class GraspPreview(Node):
    def __init__(self):
        super().__init__("grasp_preview")
        from graspgenx import get_gripper_descriptions_assets, get_checkpoints_version_dir
        from graspgenx.grasp_server import GraspGenXSampler
        from graspgenx.utils.checkpoint_io import load_model_cfg
        from graspgenx.samplers import run_planner_on_object
        self.predict = run_planner_on_object
        root = get_checkpoints_version_dir()
        cfg = load_model_cfg(root / "gen", root / "dis")
        assets = get_gripper_descriptions_assets()
        self.lines = wireframe(json.loads((assets / GRIPPER / "config.json").read_text()))
        self.sampler = GraspGenXSampler(cfg, GRIPPER,
                                       assets_dir=str(Path(os.environ["GRASPGENX_ROOT"]) / "assets"))
        self.opening = self.create_publisher(JointState, "/grasp_preopening", 8)
        self.selected = self.create_publisher(PoseArray, "/grasp_selected_tcp", 1)
        self.validator = Validator()
        self.outputs = {k: self.create_publisher(MarkerArray, "/" + k, 1) for k in LAYERS}
        self.latest = None
        self.create_subscription(PointCloud2, "/object_detector/object_cloud", self.on_cloud, 1)
        self.create_timer(1., self.refresh)
        self.get_logger().info("Ready for /object_detector/object_cloud")

    def refresh(self):
        if self.latest is not None:
            if time.monotonic() < self.expires:
                for layer, markers in self.latest.items():
                    self.outputs[layer].publish(markers)
            else:
                self.clear()

    def clear(self):
        self.latest = None
        for pub in self.outputs.values():
            pub.publish(MarkerArray(markers=[Marker(action=Marker.DELETEALL)]))

    @torch.inference_mode()
    def on_cloud(self, msg):
        # Leave room for an in-flight service call and publication before
        # the task node stops waiting for this cloud at 40 seconds.
        deadline = time.monotonic() + 30.
        self.clear()
        try:
            xyz = read_points_numpy(msg, field_names=["x","y","z"]).reshape(-1,3)
            xyz = xyz[np.isfinite(xyz).all(axis=1)]
            if msg.header.frame_id != "world" or len(xyz) < 50:
                raise ValueError("Expected at least 50 finite points in world")
            # Reject arm-sized or elevated segments before generating markers.
            if np.max(xyz[:, 2]) > .16 or max(np.ptp(xyz[:, :2], axis=0)) > .16:
                raise ValueError("Expected one small tabletop object. Check the colour and mask.")
            poses, scores, _, _ = self.predict(
                xyz, self.sampler, planner="diffusion", num_grasps=256, topk_num_grasps=256)
            support = support_height(xyz)
            poses = refine_grasps(poses, xyz, support)
            if not np.isfinite(poses).all(axis=(1, 2)).any():
                raise ValueError("No overhead grasp with sufficient visible contact and clearance")
            candidates = list(ranked(poses, scores, limit=len(scores)))
            if support > 0:
                candidates += list(approach_variants(candidates))
            candidates = candidates[:48]
            if not candidates:
                raise ValueError("No finite candidates")

            def outlines(layer, items):
                return MarkerArray(markers=[
                    marker(msg.header, pose, i, self.lines, layer)
                    for i, (pose, _) in enumerate(items[:6])])

            self.latest = {LAYERS[0]: outlines(LAYERS[0], candidates)}
            self.expires = time.monotonic() + 60
            self.refresh()
            valid = self.validator.rank(candidates, deadline, xyz,
                                        table_header=msg.header if support == 0 else None)
            # Empty array means screening completed without a selection.
            tcp = PoseArray(header=msg.header)
            if valid:
                self.opening.publish(JointState(header=msg.header,
                    name=["robotiq_85_left_knuckle_joint"], position=[self.validator.pregrasp_angle]))
                for pose, _ in valid[:6]:
                    selected = marker(msg.header, pose, 0, self.lines, LAYERS[2]).pose
                    position = pose[:3, 3] + .150 * pose[:3, 2]
                    selected.position.x, selected.position.y, selected.position.z = position.tolist()
                    tcp.poses.append(selected)
                self.latest[LAYERS[1]] = outlines(LAYERS[1], valid)
                self.latest[LAYERS[2]] = outlines(LAYERS[2], valid[:1])
                self.refresh()
            self.selected.publish(tcp)
            self.get_logger().info(f"{len(xyz)} points, {len(scores)} proposals, "
                                   f"{len(candidates)} distinct, {len(valid)} passed")
        except (RuntimeError, ValueError, IndexError, KeyError) as exc:
            # Match the exact request even on rejection so MTC can finish
            # screening or request fresh perception without a 40 s timeout.
            self.selected.publish(PoseArray(header=msg.header))
            self.get_logger().error(f"Grasp preview skipped: {exc}")


if __name__ == "__main__":
    rclpy.init()
    node = GraspPreview()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.validator.close()
        node.destroy_node()
        rclpy.try_shutdown()
