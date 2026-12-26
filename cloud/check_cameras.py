"""Read-only ROS 2 stream and TF checks for the default Isaac scene."""
from time import monotonic

import rclpy
from rclpy.qos import qos_profile_sensor_data
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, Image, PointCloud2
from tf2_ros import Buffer, TransformListener


def main():
    rclpy.init()
    node = rclpy.create_node("dual_camera_check")
    tf = Buffer()
    listener = TransformListener(tf, node)
    first, frames, ready = {}, {}, set()

    def check(msg, topic, expected):
        if msg.header.frame_id != expected or not (msg.width and msg.height):
            return
        if isinstance(msg, CameraInfo):
            if not (msg.k[0] > 0 and msg.k[4] > 0):
                return
        elif not msg.data:
            return
        stamp = Time.from_msg(msg.header.stamp)
        if stamp.nanoseconds > first.setdefault(topic, stamp.nanoseconds):
            ready.add(topic)
        if topic.endswith("/depth"):
            frames[expected] = stamp

    topics = set()
    cameras = {"camera": "scene_camera_optical", "wrist_camera": "wrist_camera_optical"}
    try:
        for namespace, frame in cameras.items():
            for suffix, kind in (("rgb", Image), ("depth", Image), ("camera_info", CameraInfo),
                                 ("depth_pcl", PointCloud2)):
                name = f"/{namespace}/{suffix}"
                topics.add(name)
                node.create_subscription(kind, name,
                                         lambda msg, t=name, f=frame: check(msg, t, f),
                                         qos_profile_sensor_data)
        deadline = monotonic() + 25.
        transformed = set()
        while rclpy.ok() and monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=.2)
            for frame, stamp in frames.items():
                if tf.can_transform("world", frame, stamp):
                    transformed.add(frame)
            if ready == topics and len(transformed) == 2:
                print("Both RGB-D feeds, camera info and clouds are updating. Both depth frames have world TF.")
                return
        raise SystemExit(f"Missing or invalid streams {sorted(topics-ready)}. Missing depth TF "
                         f"{sorted(set(cameras.values())-transformed)}.")
    finally:
        listener.unregister()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
