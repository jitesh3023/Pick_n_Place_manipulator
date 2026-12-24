"""Independent depth proposals for the fixed overhead Isaac camera."""
from itertools import product

import numpy as np

CELL = .005  # metres
NEIGHBORS = [d for d in product((-1, 0, 1), repeat=3) if any(d)]


def components(points):
    """Flood-fill adjacent occupied 3D cells, keeping the original samples."""
    cells = {}
    for index, key in enumerate(np.floor(points / CELL).astype(int).tolist()):
        cells.setdefault(tuple(key), []).append(index)
    while cells:
        key, indices = cells.popitem()
        stack = [key]
        while stack:
            x, y, z = stack.pop()
            for dx, dy, dz in NEIGHBORS:
                neighbor = (x + dx, y + dy, z + dz)
                hits = cells.pop(neighbor, None)
                if hits:
                    indices.extend(hits)
                    stack.append(neighbor)
        yield points[indices]


def clusters(points):
    """Return visible surface bounds in world metres, without RGB labels."""
    points = points[np.isfinite(points).all(axis=1)]
    x, y, z = points.T
    workspace = (x > -.22) & (x < 1.10) & (abs(y) < .51)
    dx, dy = abs(x - .55), abs(y - .37)
    # Exclude the rim plus 3 mm on either side of the walls.
    inside = (dx < .157) & (dy < .107)
    outside = (dx > .173) | (dy > .123)
    results = []
    for area, mask, floor in (("table", outside, 0.), ("green bin", inside, .010)):
        raised = points[workspace & mask & (z > floor + .010)]
        for group in components(raised):
            if len(group) < 40:
                continue
            # The fixed UR base at the world origin can appear as a separate arc.
            if np.all(np.hypot(group[:, 0], group[:, 1]) < .075):
                continue
            lo, hi = group.min(axis=0), group.max(axis=0)
            # Small-part scene heuristic. Reject the arm and large fixtures.
            if hi[2] > .15 or max(hi[:2] - lo[:2]) > .16 or min(hi[:2] - lo[:2]) < .012:
                continue
            results.append((area, lo, hi))
    return sorted(results, key=lambda item: (item[0], *item[1][:2]))


def check_visibility(world, source):
    x, y, z = world.T
    if source == "green bin":
        inside = (abs(x-.55) < .157) & (abs(y-.37) < .107)
        if np.any(inside & (z >= .25)) or np.count_nonzero(inside & (abs(z-.010) < .004)) < 500:
            raise RuntimeError("Bin floor obscured or missing. Check the camera view.")
    elif np.count_nonzero((abs(z) < .004) & (abs(x-.44) < .65) & (abs(y) < .5)) < 10000:
        raise RuntimeError("Insufficient tabletop depth. Check the camera view.")


def depth_scan(node, *, stamped=False, source=None):
    from rclpy.qos import qos_profile_sensor_data
    from rclpy.wait_for_message import wait_for_message
    from sensor_msgs.msg import PointCloud2
    from sensor_msgs_py.point_cloud2 import read_points_numpy

    ok, msg = wait_for_message(PointCloud2, node, "/camera/depth_pcl",
                               qos_profile=qos_profile_sensor_data, time_to_wait=6)
    if not ok or not msg.width or msg.header.frame_id != "scene_camera_optical":
        raise RuntimeError("Expected a live overhead depth cloud.")
    xyz = read_points_numpy(msg, field_names=["x", "y", "z"]).reshape(-1, 3)
    # Same fixed optical-to-world transform as PickPlaceNode._bin_points().
    world = xyz * [1., -1., -1.] + [.5, 0., 1.5]
    if not np.isfinite(world).all(axis=1).any():
        raise RuntimeError("No finite overhead depth samples.")
    if source:
        check_visibility(world, source)
    groups = clusters(world)
    if stamped:
        stamp = msg.header.stamp
        return groups, stamp.sec + stamp.nanosec / 1e9
    return groups
