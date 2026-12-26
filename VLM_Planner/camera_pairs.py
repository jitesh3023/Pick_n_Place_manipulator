"""Transform synchronized camera clouds at their own simulation timestamps."""
from collections import deque
from time import monotonic

import numpy as np
import rclpy
from rclpy.time import Time
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py.point_cloud2 import read_points_numpy
from tf2_ros import Buffer, TransformListener, TransformException


def world_points(cloud, transform):
    q = transform.rotation
    x, y, z, w = q.x, q.y, q.z, q.w
    skew = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    rotation = np.eye(3) + 2 * (w * skew + skew @ skew)
    t = transform.translation
    xyz = read_points_numpy(cloud, field_names=["x", "y", "z"]).reshape(-1, 3)
    valid = np.isfinite(xyz).all(axis=1) & (xyz[:, 2] > 0)
    return xyz[valid] @ rotation.T + [t.x, t.y, t.z]


def pairs(node, seconds):
    tf = Buffer()
    listener = TransformListener(tf, node)
    queues = [deque(maxlen=16), deque(maxlen=16)]
    subscriptions = []
    for queue, name in zip(queues, ("camera", "wrist_camera")):
        subscriptions.append(node.create_subscription(
            PointCloud2, f"/{name}/depth_pcl", lambda msg, q=queue: q.append(msg), 5))
    deadline = monotonic() + seconds
    last = -1
    try:
        while monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.15)
            if not all(queues):
                continue
            a, b = (q[0] for q in queues)
            if (a.header.frame_id, b.header.frame_id) != ("scene_camera_optical", "wrist_camera_optical"):
                raise ValueError("Unexpected optical frame")
            ta, tb = [Time.from_msg(m.header.stamp) for m in (a, b)]
            diff = ta.nanoseconds - tb.nanoseconds
            if abs(diff) > 20_000_000:
                queues[int(diff > 0)].popleft()
                continue
            try:
                transforms = [tf.lookup_transform("world", m.header.frame_id, t).transform
                              for m, t in ((a, ta), (b, tb))]
            except TransformException:
                continue
            for q in queues:
                q.popleft()
            if tb.nanoseconds <= last or not ta.nanoseconds:
                continue
            last = tb.nanoseconds
            yield last / 1e9, diff / 1e6, transforms[1], world_points(a, transforms[0]), world_points(b, transforms[1])
    finally:
        listener.unregister()
        for sub in subscriptions:
            node.destroy_subscription(sub)
