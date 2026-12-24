"""Geometry for the default Isaac tabletop ball, in world metres."""
import numpy as np


def ball_center(points):
    """Require a curved surface consistent with the 61 mm ball on the table or bin floor."""
    if len(points) < 50 or np.ptp(points[:, 2]) < .012:
        return None
    # Solve ||p - c||^2 = r^2 with an independent constant term.
    design = np.column_stack((2 * points, np.ones(len(points))))
    fit, _, rank, _ = np.linalg.lstsq(design, (points ** 2).sum(axis=1), rcond=None)
    center = fit[:3]
    # The fixed green bin has a 10 mm floor above the tabletop.
    inside = abs(center[0] - .55) < .16 and abs(center[1] - .37) < .11
    support = .010 if inside else 0.
    if rank != 4 or abs(center[2] - support - .0305) > .003:
        return None
    radii = np.linalg.norm(points - center, axis=1)
    if np.mean(abs(radii - .0305) < .0025) < .90:
        return None
    return center


def center_ball_grasps(poses, center):
    """Keep proposed jaw azimuths and bring the pads across the equator."""
    poses = poses.copy()
    for pose in poses:
        # The sphere is rotationally symmetric. A vertical approach keeps
        # both fingertips at equal height and clear of the table.
        x = pose[:2, 0].copy()
        if np.linalg.norm(x) < 1e-6:
            x = np.array([1., 0.])
        x /= np.linalg.norm(x)
        pose[:3, 0] = [x[0], x[1], 0.]
        pose[:3, 1] = [x[1], -x[0], 0.]
        pose[:3, 2] = [0., 0., -1.]
        # TCP is 150 mm along local Z. Aim 7 mm below the equator.
        pose[:3, 3] = center + [0., 0., .150 - .007]
    return poses
