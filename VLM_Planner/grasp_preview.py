"""Preview GraspGenX candidates in Foxglove. No motion clients or robot commands."""
import json
import os
import time
from pathlib import Path

import numpy as np
import rclpy
import torch
from geometry_msgs.msg import Point
from rclpy.node import Node
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py.point_cloud2 import read_points_numpy
from visualization_msgs.msg import Marker, MarkerArray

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


def marker(header, pose, rank, points):
    m = Marker(header=header, ns="robotiq_candidates", id=rank, type=Marker.LINE_LIST)
    t = pose[:3,3].tolist()
    m.pose.position = Point(x=t[0], y=t[1], z=t[2])
    q = Rotation.from_matrix(pose[:3,:3]).as_quat().tolist()
    m.pose.orientation.x, m.pose.orientation.y, m.pose.orientation.z, m.pose.orientation.w = q
    m.scale.x = .003 if rank == 0 else .0015
    m.color.r, m.color.g, m.color.b = (0.15,1.,0.25) if rank == 0 else (1.,.72-.10*rank,.06)
    m.color.a = 1. if rank == 0 else .75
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
        self.pub = self.create_publisher(MarkerArray, "/grasp_candidates", 1)
        self.latest = None
        self.create_subscription(PointCloud2, "/object_detector/object_cloud", self.on_cloud, 1)
        self.create_timer(1., self.refresh)
        self.get_logger().info("Ready for /object_detector/object_cloud")

    def refresh(self):
        if self.latest is not None:
            if time.monotonic() < self.expires:
                self.pub.publish(self.latest)
            else:
                self.clear()

    def clear(self):
        self.latest = None
        self.pub.publish(MarkerArray(markers=[Marker(action=Marker.DELETEALL)]))

    @torch.inference_mode()
    def on_cloud(self, msg):
        self.clear()
        try:
            xyz = read_points_numpy(msg, field_names=["x","y","z"]).reshape(-1,3)
            xyz = xyz[np.isfinite(xyz).all(axis=1)]
            if msg.header.frame_id != "world" or len(xyz) < 50:
                raise ValueError("Expected at least 50 finite points in world")
            poses, scores, _, _ = self.predict(
                xyz, self.sampler, planner="diffusion", num_grasps=64, topk_num_grasps=10)
            candidates = list(ranked(poses, scores))
            if not candidates:
                raise ValueError("No finite candidates")
            self.latest = MarkerArray(markers=[
                marker(msg.header, pose, i, self.lines) for i,(pose,_) in enumerate(candidates)])
            self.expires = time.monotonic() + 60
            self.refresh()
            self.get_logger().info(
                f"{len(xyz)} points, {len(scores)} proposals. Display scores "
                + ", ".join(f"{score:.3f}" for _,score in candidates)
                + f". Peak allocation {torch.cuda.max_memory_allocated()/2**30:.2f} GiB")
        except (RuntimeError, ValueError, IndexError) as exc:
            self.get_logger().error(f"Grasp preview skipped: {exc}")


if __name__ == "__main__":
    rclpy.init()
    node = GraspPreview()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()
