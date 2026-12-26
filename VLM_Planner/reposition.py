"""Chapter 9, Step 5a. Estimate object displacement only, in world XY."""
from math import cos, sin, pi

import numpy as np

from selection import gap_mm
from push_strategies import first_feasible


def shift_options(groups, index, *, short=False):
    """Find a short translation that improves the tightest visible gap."""
    area, lo, hi = groups[index]
    if area != "green bin":
        return []
    lo, hi = np.asarray(lo), np.asarray(hi)
    before = gap_mm(groups, index)
    if before >= 35 or before < 3:
        return []
    best = {}
    trial = list(groups)
    for mm in ((10,) if short else (10, 15, 20, 25)):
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
            if k not in best or score > best[k][0]:
                best[k] = (score, delta[:2], before, after)
    return [v[1:] for v in sorted(best.values(), key=lambda v: v[0], reverse=True)]


def propose_shift(groups, index):
    options = shift_options(groups, index)
    return options[0] if options else None


def show_shifts(groups, indices):
    print("Reposition preview only. Independent estimates with side-push screening.")
    for i in indices:
        options = shift_options(groups, i)
        if not options:
            print(f"D{i+1}: no suggested shift.")
            continue
        _, lo, hi = groups[i]
        x, y = (np.asarray(lo[:2]) + hi[:2])/2
        print(f"D{i+1} at ({x:.3f}, {y:.3f}) m")
        first_feasible(groups, i, options, drag_options=shift_options(groups, i, short=True))
