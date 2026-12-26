"""Estimate bounded wrist corrections against a selected overhead target."""
import numpy as np


def visible_top(cloud, bounds):
    """Require one well covered surface matching the observed footprint."""
    x, y, z, width, depth = bounds
    span = np.array([width, depth])
    if not np.isfinite(bounds).all() or min(span) < .012 or max(span) > .16:
        raise ValueError("invalid target bounds")
    near = cloud[(abs(cloud[:, :2] - [x, y]) < span/2 + .012).all(axis=1)]
    if np.count_nonzero(near[:, 2] > z + .012) >= 20:
        raise ValueError("target obscured")
    surface = near[abs(near[:, 2] - z) < .006]
    if len(surface) < 40:
        raise ValueError("insufficient visible top")
    lo, hi = np.percentile(surface[:, :2], [1, 99], axis=0)
    extent = hi - lo
    if np.any(extent < .75 * span) or np.any(extent > span + .009):
        raise ValueError("partial or inconsistent footprint")
    bins = np.histogram2d(*surface[:, :2].T, bins=4, range=list(zip(lo, hi)))[0]
    if np.count_nonzero(bins) < 12 or not bins[1:3, 1:3].all():
        raise ValueError("disconnected or incomplete surface")
    return np.r_[(lo + hi)/2, np.median(surface[:, 2])]


def estimate(stream, bounds):
    baseline = None
    observations = []
    for stamp, _, tf, overhead, wrist in stream:
        t, r = tf.translation, tf.rotation
        pos = np.array([t.x, t.y, t.z])
        quat = np.array([r.x, r.y, r.z, r.w])
        if baseline is None:
            baseline = stamp, pos, quat
        if (np.linalg.norm(pos-baseline[1]) > .001 or
                abs(quat @ baseline[2]) < np.cos(np.deg2rad(.5)/2)):
            raise ValueError("wrist moving")
        a, b = visible_top(overhead, bounds), visible_top(wrist, bounds)
        if np.linalg.norm(a - b) > .008:
            raise ValueError("camera estimates disagree")
        observations.append([a, b])
        if len(observations) >= 3 and stamp - baseline[0] >= .10:
            if np.max(np.ptp(observations, axis=0)) > .003:
                raise ValueError("unstable target")
            first, second = np.median(observations, axis=0)
            return first, second
    raise ValueError("not enough fresh paired frames")


def preview_wrist(node, *, bounds=None, name=None):
    from camera_pairs import pairs
    from contextlib import closing
    try:
        if bounds is None:
            from inventory import scan, half_extents
            _, pose, size = scan(node, [name])[0]
            if pose is None:
                raise ValueError("no overhead target")
            rx, ry = half_extents(pose, size)
            pos = pose.position
            bounds = [pos.x, pos.y, pos.z + size.z/2, 2*rx, 2*ry]
        with closing(pairs(node, 12.)) as frames:
            overhead, wrist = estimate(frames, bounds)
    except (ValueError, RuntimeError, TimeoutError) as exc:
        print(f"Wrist estimate unavailable ({exc}). Using overhead only.")
        return
    delta = (wrist - overhead) * 1000
    print("Wrist minus overhead top (mm):", np.round(delta, 2).tolist(),
          "Proposed midpoint XY shift (mm):", np.round(delta[:2]/2, 2).tolist(),
          "(diagnostic only, no change to grasp)")


def closeup_shift(frames, bounds, *, include_cloud=False):
    """Use the saved overhead target while the hand blocks the overhead view."""
    observations = []
    previous = None
    failure = "no stable close-up"
    for stamp, transform, points in frames:
        if previous is not None and stamp <= previous:
            continue
        previous = stamp
        t, r = transform.translation, transform.rotation
        pos = np.array([t.x, t.y, t.z])
        quat = np.array([r.x, r.y, r.z, r.w])
        if not observations:
            start, origin, orientation = stamp, pos, quat
        if (not np.linalg.norm(pos-origin) <= .001 or
                not abs(quat @ orientation) >= np.cos(np.deg2rad(.5)/2)):
            # Discard the moving window. Only accept a complete new series
            # within capture_closeup's original deadline.
            observations.clear()
            failure = "wrist moving"
            start, origin, orientation = stamp, pos, quat
        observations.append(visible_top(points, bounds))
        if len(observations) >= 3 and stamp - start >= .10:
            if np.max(np.ptp(observations, axis=0)) > .003:
                raise ValueError("unstable wrist surface")
            delta = np.median(observations, axis=0) - np.asarray(bounds[:3])
            if not np.linalg.norm(delta) <= .006:
                raise ValueError("wrist surface differs from saved target")
            if include_cloud:
                return points
            return delta[:2] / 2
    raise ValueError(failure)


def beyond_fingertips(points, tcp):
    """Exclude the gripper side of the tool's tip plane from the close-up."""
    q, p = tcp.rotation, tcp.translation
    axis = np.array([2*(q.x*q.z + q.w*q.y), 2*(q.y*q.z - q.w*q.x),
                     1 - 2*(q.x*q.x + q.y*q.y)])
    return points[(points - [p.x, p.y, p.z]) @ axis > .002]


def capture_closeup(bounds, after_ns, timeout=8., *, include_cloud=False):
    """Isolated short-lived reader. No spinning the task server's executor."""
    from collections import deque
    from time import monotonic
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.time import Time
    from tf2_ros import Buffer, TransformException, TransformListener
    from sensor_msgs.msg import PointCloud2
    from camera_pairs import world_points

    node = rclpy.create_node("pregrasp_wrist", use_global_arguments=False)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    queue = deque(maxlen=8)

    def frames():
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            executor.spin_once(timeout_sec=.10)
            if not queue:
                continue
            msg = queue[0]
            stamp = Time.from_msg(msg.header.stamp)
            if stamp.nanoseconds <= after_ns or msg.header.frame_id != "wrist_camera_optical":
                queue.popleft()
                continue
            try:
                tf = buffer.lookup_transform("world", msg.header.frame_id, stamp).transform
                tcp = buffer.lookup_transform("world", "grasp_tcp", stamp).transform
            except TransformException:
                continue
            queue.popleft()
            yield stamp.nanoseconds / 1e9, tf, beyond_fingertips(world_points(msg, tf), tcp)

    try:
        node.create_subscription(PointCloud2, "/wrist_camera/depth_pcl", lambda msg: queue.append(msg), 2)
        return closeup_shift(frames(), bounds, include_cloud=include_cloud)
    finally:
        listener.unregister()
        executor.shutdown()
        node.destroy_node()
