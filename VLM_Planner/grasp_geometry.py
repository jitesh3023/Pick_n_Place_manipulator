"""Refine GraspGenX overhead poses using visible geometry in world metres."""
import numpy as np

TCP_LENGTH = .150
PAD_OFFSET = .010
MIN_CLEARANCE = .018
MAX_SPAN = .085 - .006  # 3 mm approach margin per finger
PAD_HALF_WIDTH = .010


def support_height(points):
    """Known support planes in the current Isaac scene."""
    x, y = np.median(points[:, :2], axis=0)
    return .010 if abs(x - .55) < .16 and abs(y - .37) < .11 else 0.


def refine_grasps(poses, points, support):
    """Keep score indices intact. Invalid poses are omitted by ranked()."""
    refined = np.full_like(poses, np.nan, dtype=float)
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 50 or not np.isfinite(support):
        return refined
    for i, pose in enumerate(poses):
        if not np.isfinite(pose).all() or pose[2, 2] > -.85:
            continue
        # Level both fingertips while retaining jaw azimuth and approach
        # tilt about the jaw axis (useful near a bin wall).
        jaw = np.array([*pose[:2, 0], 0.], dtype=float)
        if np.linalg.norm(jaw) < 1e-6:
            continue
        jaw /= np.linalg.norm(jaw)
        across = np.array([-jaw[1], jaw[0], 0.])
        approach = pose[:3, 2] - jaw * (jaw @ pose[:3, 2])
        approach /= np.linalg.norm(approach)
        tcp = pose[:3, 3] + TCP_LENGTH * pose[:3, 2]
        u, v = points @ jaw, points @ across
        lo, hi = np.percentile(v, [1, 99])
        if hi - lo < PAD_HALF_WIDTH or not lo <= tcp @ across <= hi:
            continue
        # Bias towards the middle without moving out of the proposed
        # contact patch on long or non-convex objects.
        mid = np.clip((lo + hi)/2, tcp @ across - PAD_HALF_WIDTH,
                      tcp @ across + PAD_HALF_WIDTH)
        patch = abs(v - mid) <= PAD_HALF_WIDTH
        if patch.sum() < 12:
            continue
        left, right = np.percentile(u[patch], [1, 99])
        if not .006 < right - left <= MAX_SPAN or not left <= tcp @ jaw <= right:
            continue
        # Require visible material across the span and at both contacts.
        counts, _ = np.histogram(u[patch], bins=6, range=(left, right))
        if np.min(counts) < 2:
            continue
        top = np.percentile(points[patch, 2], 98)
        height = top - support
        depth = max(MIN_CLEARANCE, height/2 - PAD_OFFSET)
        if depth + .005 > height:
            continue
        tip = jaw * ((left + right)/2) + across * mid
        tip[2] = support + depth
        refined[i] = pose
        refined[i, :3, :3] = np.column_stack((jaw, np.cross(approach, jaw), approach))
        refined[i, :3, 3] = tip - TCP_LENGTH * approach
    return refined


def approach_variants(candidates):
    """Try level and tilted approaches around the same jaw axis and TCP."""
    for angle in (0., .35, -.35):
        for pose, score in candidates:
            jaw = pose[:3, 0]
            tip = pose[:3, 3] + TCP_LENGTH * pose[:3, 2]
            approach = np.sin(angle) * np.array([-jaw[1], jaw[0], 0.])
            approach[2] = -np.cos(angle)
            if pose[:3, 2] @ approach > .99:
                continue
            variant = pose.copy()
            variant[:3, 1] = np.cross(approach, jaw)
            variant[:3, 2] = approach
            variant[:3, 3] = tip - TCP_LENGTH * approach
            yield variant, score - .02


def required_opening(pose, points):
    """Estimate symmetric opening around this TCP, including 5 mm per pad."""
    tip = pose[:3, 3] + TCP_LENGTH * pose[:3, 2]
    jaw = pose[:3, 0]
    lateral = np.array([-jaw[1], jaw[0], 0.])
    delta = points - tip
    patch = delta[abs(delta @ lateral) <= PAD_HALF_WIDTH]
    if len(patch) < 12:
        return None
    extent = np.max(np.abs(patch @ jaw))
    gap = 2 * extent + .010
    if not 0 < gap <= .085:
        return None
    return min(.085, np.ceil(gap / .005 - 1e-6) * .005)


def opening_angle(gap, separations):
    """Largest sampled joint angle with at least the requested pad gap."""
    if not 0 < gap <= .085 or not np.all(np.isfinite(separations)):
        raise ValueError("Invalid gripper opening")
    widths = .085 + (np.asarray(separations) - separations[0])
    if not np.all(np.diff(widths) < 0):
        raise ValueError("Unexpected gripper kinematics")
    return float(np.flatnonzero(widths >= gap - 1e-9)[-1]) * .005
