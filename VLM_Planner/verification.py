"""Step 5: use two observations to check a single released object."""
from dataclasses import dataclass
import math
import time

from depth_inventory import depth_scan
from inventory import fuse, scan


@dataclass(frozen=True)
class MissedPick:
    name: str
    stamp: float


def center(group):
    _, lo, hi = group
    return ((lo[0]+hi[0])/2, (lo[1]+hi[1])/2)


class MissingDetection(ValueError):
    """No detector hit, distinct from an ambiguous depth match."""


def observe(node, name):
    detections = scan(node, [name])
    groups, stamp = depth_scan(node, stamped=True)
    if detections[0][1] is None:
        raise MissingDetection(f"{name} not detected")
    labels, _ = fuse(groups, detections)
    hits = [group for group, names in zip(groups, labels) if name in names]
    if len(hits) != 1:
        raise ValueError(f"No unique RGB and depth match for {name}.")
    return hits[0], stamp, groups


def check_observation(hit, groups, destination, before, index):
    area, lo, hi = hit
    original = before[index]
    if area != destination:
        raise ValueError(f"Object observed on {area}, expected {destination}.")
    if any(g[0] == original[0] and math.dist(center(g), center(original)) < .025
           for g in groups):
        raise ValueError("Original pickup location still appears occupied.")
    if any(g[0] == destination and math.dist(center(g), center(hit)) < .025
           for g in before):
        raise ValueError("Destination already contained a similar-position cluster.")
    check_dimensions(hit, original)


def check_dimensions(hit, original):
    area, lo, hi = hit
    # Compare height above each support and footprint diagonal across rotations.
    source_height = original[2][2] - (.010 if original[0] == "green bin" else 0.)
    final_height = hi[2] - (.010 if area == "green bin" else 0.)
    old_span = math.dist(original[1][:2], original[2][:2])
    if (abs(source_height-final_height) > .015 or
            abs(old_span-math.dist(lo[:2], hi[:2])) > .030):
        raise ValueError("Observed dimensions differ from the selected object.")


def verify_placement(node, name, destination, before, index):
    previous = None
    for _ in range(2):
        time.sleep(.5)
        hit, stamp, groups = observe(node, name)
        original = before[index]
        if hit[0] == original[0] and math.dist(center(hit), center(original)) < .025:
            check_dimensions(hit, original)
        else:
            check_observation(hit, groups, destination, before, index)
        if previous is not None:
            earlier, start = previous
            if earlier[0] != hit[0]:
                raise ValueError("Object changed areas during verification.")
            if stamp - start < .2:
                raise ValueError("Insufficient time between depth observations.")
            if (math.dist(center(earlier), center(hit)) > .008 or
                    abs(earlier[2][2]-hit[2][2]) > .005):
                raise ValueError("Object position has not settled.")
        previous = hit, stamp
    if hit[0] == original[0]:
        return MissedPick(name, stamp)
    x, y = center(hit)
    print(f"Placement verified: {name} at {destination}, xy=({x:.3f}, {y:.3f}) m.")
    return True
