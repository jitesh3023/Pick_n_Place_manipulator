"""Bounded recovery for a blocked bin-to-table goal."""
import json
import math
import time

import numpy as np

from conversation import state
from push_strategies import first_feasible
from reposition import shift_options
from selection import gap_mm
from transfer import submit
from verification import center, observe


def verify_shift(before, index, delta, hit, after):
    old = before[index]
    if hit[0] != "green bin" or len(before) != len(after):
        raise RuntimeError("Bin membership or scene count changed after reposition")
    target = next(i for i, group in enumerate(after) if group is hit)
    moved = np.subtract(center(hit), center(old))
    length = np.linalg.norm(delta)
    along = moved @ delta / length
    if not (.004 <= along <= length+.008 and
            np.linalg.norm(moved-along*delta/length) <= .008):
        raise RuntimeError(f"Reposition unverified: {along*1000:.1f} mm along the requested "
                           f"{length*1000:.1f} mm shift. No grasp retry.")
    if gap_mm(after, target) < gap_mm(before, index)+3:
        raise RuntimeError("Reposition did not improve clearance")
    remaining = [j for j in range(len(after)) if j != target]
    for j, group in enumerate(before):
        if j == index:
            new = hit
        else:
            matches = [k for k in remaining if group[0] == after[k][0]
                       and math.dist(center(group), center(after[k])) < .006]
            if len(matches) != 1:
                raise RuntimeError("Neighbour moved or disappeared during reposition")
            remaining.remove(matches[0])
            new = after[matches[0]]
        if (abs(group[2][2]-new[2][2]) > .006 or
                abs(math.dist(group[1][:2], group[2][:2])-math.dist(new[1][:2], new[2][:2])) > .012):
            raise RuntimeError("Object geometry changed during reposition")
    return target


def recover(node, groups, candidates, stamp):
    for index, name in candidates:
        def instruction(mode, delta):
            request = dict(mode=mode, delta=delta.tolist(), bounds=np.asarray(groups[index][1:]).tolist())
            return "inventory_push "+json.dumps(request)

        def contact_plan(mode, delta):
            try:
                submit(node, instruction(mode, delta), plan_only=True)
            except RuntimeError as exc:
                if str(exc) == "No complete reposition path. No movement requested.":
                    return False
                raise
            return True

        selected = first_feasible(groups, index, shift_options(groups, index), contact_plan=contact_plan,
                                  drag_options=shift_options(groups, index, short=True))
        if selected is None:
            continue
        mode, delta = selected
        print(f"Repositioning {name} with {mode}.")
        submit(node, instruction(mode, delta), plan_only=False)
        hand = state(node)
        if hand["moveit_attached"] or not abs(hand["knuckle_rad"]) < .02:
            raise RuntimeError("Reposition ended without an open empty gripper")
        previous = None
        for _ in range(2):
            time.sleep(.6)
            hit, later, after = observe(node, name)
            if later <= stamp or (previous is not None and
                    (later-stamp < .2 or math.dist(center(hit), center(previous)) > .004)):
                raise RuntimeError("Reposition observations stale or unsettled")
            new_index = verify_shift(groups, index, delta, hit, after)
            previous, stamp = hit, later
        print(f"Verified {name} clearance {gap_mm(groups, index)} -> {gap_mm(after, new_index)} mm. Retrying grasp.")
        return after, new_index, stamp, name
    return None
