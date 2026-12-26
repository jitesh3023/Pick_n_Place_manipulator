"""Chapter 9, Step 5a. Estimate object displacement only, in world XY."""
from math import cos, sin, pi

import numpy as np

from selection import gap_mm


def propose_shift(groups, index):
    """Find a short translation that improves the tightest visible gap."""
    area, lo, hi = groups[index]
    if area != "green bin":
        return None
    lo, hi = np.asarray(lo), np.asarray(hi)
    before = gap_mm(groups, index)
    if before >= 35 or before < 3:
        return None
    best = None
    trial = list(groups)
    for mm in (10, 15, 20, 25):
        for k in range(16):
            angle = k*pi/8
            delta = np.array([cos(angle), sin(angle), 0.]) * (mm/1000)
            # Bound the entire swept footprint, including diagonal motion.
            trial[index] = (area, np.minimum(lo, lo+delta), np.maximum(hi, hi+delta))
            if gap_mm(trial, index) < before:
                continue
            trial[index] = (area, lo+delta, hi+delta)
            after = gap_mm(trial, index)
            if after < before+5:
                continue
            # Prefer the shortest shift reaching the heuristic target gap.
            score = (min(after, 35), -mm, after)
            if best is None or score > best[0]:
                best = (score, delta[:2], before, after)
    return best[1:] if best else None


def show_shifts(groups, indices):
    print("Reposition preview only. Independent estimates, gripper access unchecked.")
    for i in indices:
        proposal = propose_shift(groups, i)
        if proposal is None:
            print(f"D{i+1}: no suggested shift.")
            continue
        delta, before, after = proposal
        dx, dy = np.round(delta*1000, 1) + 0.0
        _, lo, hi = groups[i]
        x, y = (np.asarray(lo[:2]) + hi[:2])/2
        print(f"D{i+1} at ({x:.3f}, {y:.3f}) m: world XY shift ({dx:+.1f}, {dy:+.1f}) mm, "
              f"estimated gap {before} -> {after} mm.")
