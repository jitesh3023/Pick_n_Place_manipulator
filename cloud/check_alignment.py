"""Read-only alignment measurements for the fixed Isaac tabletop and bin."""
import argparse
from pathlib import Path
import sys

import numpy as np
import rclpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "VLM_Planner"))
from camera_pairs import pairs


def landmarks(points):
    """Fixed scene reference patches. Missing observations stay undefined."""
    x, y, z = points.T
    table = (x > .74) & (x < 1.06) & (y > .29) & (abs(z) < .015)
    patches = (
        (z[table & (y < .49)], 50),
        (x[(abs(x-.72) < .02) & (y > .28) & (y < .46) & (abs(z-.095) < .004)], 99),
        (y[table & (abs(y-.51) < .03)], 99),
    )
    return np.array([np.percentile(p, percentile) if len(p) >= 50 else np.nan
                     for p, percentile in patches])


def shared_table(a, b):
    """Compare tabletop heights only in 1 cm cells clear in both views."""
    def grid(points):
        x, y, z = points.T
        keep = ((x > .05) & (x < 1.05) & (abs(y) < .49) &
                ~((abs(x-.55) < .18) & (abs(y-.37) < .13)))
        cells = ((x[keep]*100).astype(int)*100 + ((y[keep]+.5)*100).astype(int))
        heights = np.full(10600, -np.inf)
        np.maximum.at(heights, cells, z[keep])
        return heights
    za, zb = grid(a), grid(b)
    valid = (abs(za) < .015) & (abs(zb) < .015)
    return np.median(abs(za[valid]-zb[valid])) if valid.sum() >= 30 else np.nan


def top_center(points, xy):
    """Measure an isolated visible top near a user-supplied world XY seed."""
    nearby = points[(abs(points[:, :2] - xy) < .045).all(axis=1)]
    nearby = nearby[(nearby[:, 2] > .012) & (nearby[:, 2] < .15)]
    if len(nearby) < 50:
        return np.full(3, np.nan)
    top = np.percentile(nearby[:, 2], 98)
    face = nearby[abs(nearby[:, 2] - top) < .002]
    if len(face) < 50 or np.max(abs(face[:, :2] - xy)) > .043:
        return np.full(3, np.nan)
    lo, hi = np.percentile(face[:, :2], [1, 99], axis=0)
    return np.r_[(lo + hi)/2, np.median(face[:, 2])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=30.)
    parser.add_argument("--samples", type=int, default=10)
    parser.add_argument("--target-xy", type=float, nargs=2, metavar=("X", "Y"),
                        help="World coordinates of an isolated flat top in both views, in metres")
    args = parser.parse_args()
    names = ["table Z", "bin right X", "table edge Y", "shared table Z"]
    if args.target_xy:
        names.extend(["top X", "top Y", "top Z"])
    rclpy.init()
    node = rclpy.create_node("check_camera_alignment")
    stream = pairs(node, args.seconds)
    errors = []
    try:
        print("sim_s skew_ms wrist_xyz_m | absolute differences (mm): table_z bin_right_x table_edge_y shared_table_z" + (" top_x top_y top_z" if args.target_xy else ""))
        for stamp, skew, transform, overhead, wrist in stream:
            pos = transform.translation
            diff = np.r_[abs(landmarks(wrist) - landmarks(overhead)), shared_table(overhead, wrist)] * 1000
            if args.target_xy:
                a, b = (top_center(p, args.target_xy) for p in (overhead, wrist))
                diff = np.r_[diff, abs(a - b) * 1000]
            errors.append(diff)
            print(f"{stamp:.3f} {skew:+.2f} {pos.x:.4f} {pos.y:.4f} {pos.z:.4f} |",
                  *(f"{v:.3f}" if np.isfinite(v) else "unseen" for v in diff), flush=True)
            if len(errors) >= args.samples:
                break
    finally:
        stream.close()
        node.destroy_node()
        rclpy.shutdown()
    if not errors:
        raise SystemExit("No paired clouds with timestamped transforms.")
    for name, values in zip(names, np.array(errors).T):
        seen = values[np.isfinite(values)]
        if not len(seen):
            print(f"{name}: no shared observation")
            continue
        print(f"{name}: {len(seen)}/{len(errors)} pairs, median {np.median(seen):.3f} mm,"
              f" maximum {max(seen):.3f} mm")
    if not np.isfinite(errors).any():
        raise SystemExit("No landmarks shared by both cameras.")


if __name__ == "__main__":
    main()
