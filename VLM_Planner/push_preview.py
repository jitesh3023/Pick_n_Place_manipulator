"""Read-only side-push path screening for Chapter 9."""
import json
import re
from pathlib import Path
import subprocess
import sys
from time import monotonic

import numpy as np


def surface_path(groups, i, delta, mode, lo, hi):
    """Estimate contact from the closed 2F-85 fingertip mesh in grasp_tcp."""
    center = (hi[:2]+lo[:2])/2
    direction = delta / np.linalg.norm(delta)
    pose = np.eye(4)
    if mode == "top-drag":
        # Align both distal edges with the longer dimension of the visible box.
        jaw = np.eye(2)[np.argmax(hi[:2]-lo[:2])]
        if np.any((hi[:2]-lo[:2]) < .024 + .004*jaw):
            raise ValueError("insufficient top footprint for both fingertips")
        pose[:3, :3] = [[*jaw, 0], [jaw[1], -jaw[0], 0], [0, 0, -1]]
        contact = np.r_[center, hi[2]+.0131]
        release = np.array([0., 0., .005])
    else:
        # Tilt the wrist toward the interior. The forward tip is lowest.
        c, s = np.cos(np.pi/6), np.sin(np.pi/6)
        pose[:3, 0] = [*(direction*c), -s]
        pose[:3, 1] = [direction[1], -direction[0], 0.]
        pose[:3, 2] = [*(-direction*s), -c]
        rear = center - np.where(abs(direction)>1e-6, np.sign(direction), 0)*(hi[:2]-lo[:2])/2
        # Place the leading edge of the pad just below the upper rim.
        edge = pose[:3, :3] @ np.array([.0118, 0., .0122])
        contact = np.r_[rear, hi[2]-.004] - edge
        release = np.r_[-direction*.003, .003]
    end = contact + np.r_[delta, 0.]
    start = contact + release
    finish = end + release
    points, phases = [], []
    for phase, a, b in (
            ("descent", np.r_[start[:2], .18], start),
            ("approach", start, contact),
            (mode, contact, end),
            ("withdrawal", end, finish),
            ("lift", finish, np.r_[finish[:2], .18])):
        steps = int(np.ceil(np.linalg.norm(b-a)/.003))
        segment = np.linspace(a, b, steps+1)[int(bool(points)):]
        points.extend(segment)
        phases.extend([phase]*len(segment))
    points = np.array(points)
    # Check both distal pad envelopes. MoveIt also checks the full robot.
    for sign in (-1, 1):
        pads = points + pose[:3, :3] @ [sign*.009, 0., .0126]
        extent = abs(pose[:3, :3]) @ [.004, .011, .001]
        if np.any(abs(pads[:, :2]-[.55, .37])+extent[:2] > [.158, .108]):
            raise ValueError("distal pad too close to bin wall")
        for j, (area, lower, upper) in enumerate(groups):
            if j == i or area != "green bin":
                continue
            overlap = ((pads[:, :2]+extent[:2]+.002 >= lower[:2]) &
                       (pads[:, :2]-extent[:2]-.002 <= upper[:2])).all(axis=1)
            if np.any(overlap & (pads[:, 2]-extent[2] <= upper[2]+.002)):
                raise ValueError(f"finger near D{j+1}")
    if mode == "top-drag":
        # Isaac's position drives sag under load. Calibrate near 0.61 m
        # reach using the measured free-space TCP trace; update along the drag.
        reach = np.linalg.norm(points[:, :2], axis=1)
        points[:, 2] += np.clip(.00424 + .016*(reach-.612), .003, .008)
    return pose, points, phases


def side_path(groups, i, delta, mode="open"):
    """Build one local TCP path with a fixed jaw orientation and opening."""
    area, low, high = groups[i]
    lo, hi = np.asarray(low), np.asarray(high)
    length = np.linalg.norm(delta)
    if (area != "green bin" or not 0 < length <= .025001 or
            not np.isfinite([lo, hi]).all() or np.any(hi[:2] <= lo[:2])
            or not .040 <= hi[2] <= .13):
        raise ValueError("unsupported target bounds or shift")
    direction = delta / length
    center = (hi[:2]+lo[:2])/2
    if mode in ("top-drag", "tilted"):
        return surface_path(groups, i, delta, mode, lo, hi)
    span = (hi[:2]-lo[:2]) @ abs(direction)
    rear = center - direction*span/2
    half_spacing = .0495
    if mode == "open":
        if span + .006 > .085:
            raise ValueError("target too wide for open jaws")
        jaw = direction
        contact = rear + direction*.0425
    elif mode in ("closed", "single+", "single-"):
        # Push with the narrow sides of the pads. Align the active pad
        # with the supporting edge (or corner) of the visible footprint.
        jaw = np.array([-direction[1], direction[0]])
        support = center - np.where(abs(direction) > 1e-6, np.sign(direction), 0)*(hi[:2]-lo[:2])/2
        contact = support - direction*.012
        if mode == "closed":
            half_spacing = .013  # 12 mm residual gap at the SRDF 0.7 rad position
            contact -= jaw*half_spacing
        else:
            contact -= jaw*half_spacing*(1 if mode == "single+" else -1)
    else:
        raise ValueError("unknown push mode")
    across = np.array([jaw[1], -jaw[0]])
    start = contact - direction*.003
    end = contact + delta
    z = (.010 + hi[2])/2
    above = .18
    points = []
    phases = []
    for phase, a, b in (
            ("descent", [*start, above], [*start, z]),
            ("approach", [*start, z], [*contact, z]),
            ("push", [*contact, z], [*end, z]),
            ("withdrawal", [*end, z], [*(end-direction*.003), z]),
            ("lift", [*(end-direction*.003), z], [*(end-direction*.003), above])):
        steps = int(np.ceil(np.linalg.norm(np.subtract(b, a))/.003))
        for p in np.linspace(a, b, steps+1)[int(bool(points)):]:
            for sign in (-1, 1):
                pad = p[:2] + sign*jaw*half_spacing
                extent = abs(jaw)*.007 + abs(across)*.012
                if np.any(abs(pad-[.55, .37])+extent > [.158, .108]):
                    raise ValueError(f"finger too close to bin wall during {phase}")
                for j, (other, lower, upper) in enumerate(groups):
                    if j == i or other != area:
                        continue
                    if (np.all(pad+extent+.002 >= lower[:2]) and
                            np.all(pad-extent-.002 <= upper[:2])):
                        raise ValueError(f"finger near D{j+1} during {phase}")
            points.append(p)
            phases.append(phase)
    pose = np.eye(4)
    pose[:2, 0], pose[:2, 1], pose[2, 2] = jaw, across, -1.
    return pose, np.array(points), phases


class ScreeningUnavailable(ValueError):
    pass


def screen_path(groups, i, delta, mode="open"):
    pose, points, phases = side_path(groups, i, delta, mode)
    _, lo, hi = groups[i]
    data = json.dumps([pose.tolist(), points.tolist(), np.asarray([lo, hi]).tolist(), mode])
    try:
        result = subprocess.run([sys.executable, "-X", "faulthandler", str(Path(__file__).resolve())],
                                input=data, text=True, capture_output=True, timeout=35, check=True)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip().splitlines()
        raise ScreeningUnavailable(f"worker exit {exc.returncode}: {detail[-1][:180] if detail else str(exc)}") from exc
    except (subprocess.SubprocessError, OSError) as exc:
        raise ScreeningUnavailable(f"MoveIt screening unavailable ({exc})") from exc
    for line in result.stdout.splitlines():
        if line.startswith("PATH: "):
            message = line[6:]
            match = re.fullmatch(r"collision at waypoint (\d+)", message)
            if match:
                idx = int(match[1])-1
                message += f" during {phases[idx]} at TCP z={points[idx, 2]:.3f} m"
                pair = re.search(r"contact between '([^']+)' .*? and '([^']+)'",
                                 result.stderr + result.stdout)
                if pair:
                    message += f" ({pair[1]} / {pair[2]})"
            return message
    raise ScreeningUnavailable("missing MoveIt screening result")


def worker():
    if int(np.__version__.split(".")[0]) >= 2:
        raise RuntimeError("Use the pick environment with NumPy 1.x")
    import rclpy
    from grasp_validation import Validator
    data = json.load(sys.stdin)
    pose, points, bounds = map(np.asarray, data[:3])
    rclpy.init(args=[])
    try:
        validator = Validator()
        try:
            # Other subscriptions may wake spin_once before the latched URDF.
            deadline = monotonic() + 4
            while not validator.xml and monotonic() < deadline:
                validator.executor.spin_once(timeout_sec=.25)
            validator.prepare(bounds)
            angle = .7 if data[3] in ("closed", "top-drag", "tilted") else 0.
            validator.state.set_joint_group_active_positions("gripper", np.array([angle]))
            validator.state.update()
            result = validator.check(pose, monotonic()+25, path=points)
            print("PATH:", result if isinstance(result, str) else
                  f"{len(points)} local waypoints passed static checks. Contact unverified.")
        finally:
            validator.close()
    finally:
        rclpy.shutdown()


if __name__ == "__main__":
    worker()
