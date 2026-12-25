"""One observation and a geometry-based fallback for blocked bin grasps."""
import numpy as np

from grasp_geometry import TCP_LENGTH, refine_grasps, required_opening
from wrist_refinement import visible_top


def alternatives(wrist, overhead, bounds, yaw, interior):
    """Rank vertical jaw pairs by observed space on both sides of the target."""
    center = visible_top(wrist, bounds)
    fresh = visible_top(overhead, bounds)
    if (np.linalg.norm(center - bounds[:3]) > .006 or
            np.linalg.norm(fresh - bounds[:3]) > .006):
        raise ValueError("Object moved since selection")
    span = np.asarray(bounds[3:])
    local = []
    for cloud in (wrist, overhead):
        local.append(cloud[(abs(cloud[:, :2] - center[:2]) < .10).all(axis=1)])
    scene = np.vstack(local)
    face = local[0][(abs(local[0][:, :2] - center[:2]) <= span/2 + .003).all(axis=1)
                    & (abs(local[0][:, 2] - center[2]) < .006)]
    seeds = []
    for angle in yaw + np.arange(12) * np.pi/12:
        c, s = np.cos(angle), np.sin(angle)
        pose = np.eye(4)
        pose[:3, :3] = [[c, s, 0], [s, -c, 0], [0, 0, -1]]
        pose[:3, 3] = center + [0, 0, TCP_LENGTH]
        seeds.append(pose)
    poses = refine_grasps(np.array(seeds), face, .010)
    ranked = []
    for pose in poses:
        if not np.isfinite(pose).all():
            continue
        tip = pose[:3, 3] + TCP_LENGTH * pose[:3, 2]
        gap = required_opening(pose, face)
        if gap is None:
            continue
        # Check both finger bodies, including the outside edges near the rim.
        jaw, across = pose[:2, 0], pose[:2, 1]
        delta = scene[:, :2] - tip[:2]
        along, lateral = delta @ jaw, abs(delta @ across)
        margin = .05
        for side in (-1, 1):
            distance = side * along - gap/2
            strip = (distance >= 0) & (lateral <= .012)
            pad = strip & (distance <= .014)
            corners = np.array([tip[:2] + side*jaw*d + across*w
                                for d in (gap/2, gap/2+.014) for w in (-.012, .012)])
            wall = np.min(np.array(interior[2:]) - abs(corners - interior[:2]))
            obstacles = distance[strip & (scene[:, 2] >= tip[2]-.012)]
            if (wall < .002 or (len(obstacles) and obstacles.min() < .016)
                    or any(not np.any(pad
                                      & ((delta @ across)*half > 0)
                                      & (abs(scene[:, 2]-.010) < .004)) for half in (-1, 1))):
                break
            margin = min(margin, wall, obstacles.min()-.014 if len(obstacles) else .05)
        else:
            ranked.append((pose, float(margin)))
    return sorted(ranked, key=lambda item: -item[1]), face


def screen(ranked, face):
    from time import monotonic
    from grasp_validation import Validator
    from geometry_msgs.msg import PoseStamped
    import PyKDL

    validator = Validator()
    try:
        valid = validator.rank(ranked, monotonic()+30., face)
        candidates = []
        for pose, _ in valid[:6]:
            tcp = PoseStamped()
            tcp.header.frame_id = "world"
            p, q = tcp.pose.position, tcp.pose.orientation
            p.x, p.y, p.z = (pose[:3, 3] + TCP_LENGTH*pose[:3, 2]).tolist()
            q.x, q.y, q.z, q.w = PyKDL.Rotation(*pose[:3, :3].flatten().tolist()).GetQuaternion()
            candidates.append(tcp)
        return candidates, validator.pregrasp_angle if candidates else None
    finally:
        validator.close()
