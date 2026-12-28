"""Step 6: one approval per goal, one verification per transfer."""
import math

from conversation import state
from depth_inventory import depth_scan
from inventory import detector_name, discover, fuse, scan, show_inventory
from reposition import show_shifts
from push_feedback import recover
from selection import select_next, show_selection
from transfer import MissingObject, NoGrasp, ObservationBlocked, transfer_one, transfer_query
from verification import MissedPick, center


def alternate_queries(source, groups, detections):
    """Try existing geometry-based aliases only for unresolved descriptions."""
    names, _ = fuse(groups, detections)
    matched = {name for row in names for name in row}
    tried = {detector_name(name) for name, _, _ in detections}
    queries = []
    for (area, lo, hi), row in zip(groups, names):
        if area != source or row:
            continue
        bounds = [*center((area, lo, hi)), hi[2], hi[0]-lo[0], hi[1]-lo[1]]
        for name, _, _ in detections:
            if name in matched or name.endswith("(repeated label)"):
                continue
            query = transfer_query([name], bounds, area)
            if query not in tried:
                queries.append(query)
                tried.add(query)
    return queries


def observe_scene(node, source, infer, frame):
    robot = state(node)
    if robot["moveit_attached"] or not abs(robot["knuckle_rad"]) < .02:
        raise RuntimeError("Check the gripper before scanning the workspace.")
    labels = discover(frame(node), infer)
    print("Qwen proposes:", ", ".join(labels) or "no labels")
    detections = scan(node, labels) if labels else []
    groups, stamp = depth_scan(node, source=source, stamped=True)
    extra = alternate_queries(source, groups, detections)
    if extra:
        print("Checking alternate detector labels:", ", ".join(extra))
        detections.extend(scan(node, extra))
        groups, stamp = depth_scan(node, source=source, stamped=True)
    return groups, show_inventory(groups, detections), stamp


def check_progress(expected, current):
    # IDs are local to one frame. Match the untouched objects by position.
    remaining = list(current)
    for old in expected:
        hits = [i for i, new in enumerate(remaining)
                if math.dist(center(old), center(new)) < .025]
        if len(hits) != 1:
            raise RuntimeError("A remaining source object moved or disappeared. Check the scene.")
        remaining.pop(hits[0])
    if remaining:
        raise RuntimeError("Unexpected source objects after transfer. Check the scene.")


def run_goal(node, goal, grasp, execute, infer, frame):
    missing = []
    try:
        return _run_goal(node, goal, grasp, execute, infer, frame, missing)
    finally:
        if missing:
            print("Goal incomplete. Missing or unverified:", ", ".join(missing))


def _run_goal(node, goal, grasp, execute, infer, frame, missing):
    source = goal["source"]
    pending = None
    previous_stamp = None
    expected = None
    verified = 0
    pushed = set()
    skipped = []
    while True:
        groups, labels, stamp = observe_scene(node, source, infer, frame)
        if previous_stamp is not None and stamp <= previous_stamp:
            raise RuntimeError("Stale depth scan. Goal completion unverified.")
        previous_stamp = stamp
        current = [g for g in groups if g[0] == source]
        if expected is not None:
            check_progress(expected, current)
        if pending is not None:
            # Every other object must still be accounted for in both areas.
            destination = goal["destination"]
            check_progress(pending, [g for g in groups if g[0] == destination])
            again, later = depth_scan(node, source=destination, stamped=True)
            if later <= stamp:
                raise RuntimeError("Stale recovery scan.")
            check_progress(pending, [g for g in again if g[0] == destination])
            check_progress(expected, [g for g in again if g[0] == source])
            previous_stamp = later
            pending = None
            print("Remaining scene consistent. Continuing with the original goal.")
        print(f"Verified transfers: {verified}. Visible candidates on {source}: {len(current)}.")
        if not current:
            # Check again without inferring another motion or assuming hidden objects moved.
            again, later = depth_scan(node, source=source, stamped=True)
            if later <= previous_stamp or any(g[0] == source for g in again):
                raise RuntimeError("Source clearance not confirmed by a second fresh scan.")
            print(f"No visible depth candidates remain on {source}. Check for hidden objects.")
            return verified
        eligible = labels.copy()
        # Scene IDs change on rescan. Keep missed picks as obstacles only.
        for j, old in enumerate(skipped):
            matches = [i for i, g in enumerate(groups) if g[0] == source
                       and math.dist(center(g), center(old)) < .025]
            if len(matches) != 1:
                raise RuntimeError("Cannot track a skipped object. Check the scene.")
            i = matches[0]
            skipped[j] = groups[i]
            eligible[i] = []
        # An ambiguous label must not become a fallback motion target.
        for i, (area, lo, hi) in enumerate(groups):
            if area == source and labels[i]:
                try:
                    transfer_query(labels[i], [*center(groups[i]), hi[2], hi[0]-lo[0], hi[1]-lo[1]], source)
                except ValueError:
                    eligible[i] = []
        choice = select_next(goal, groups, eligible, infer)
        show_selection(choice)
        if choice is None:
            return verified
        blocked = []
        if not execute and source == "green bin" and grasp == "graspgenx":
            show_shifts(groups, [i for i, g in enumerate(groups) if g[0] == source and eligible[i]])
        if execute and expected is None:
            recovery = ("including one guarded push per blocked label, "
                        if source == "green bin" and grasp == "graspgenx" else "")
            prompt = (f"Execute the whole goal in Isaac Sim using {grasp} "
                      f"(up to {len(current)} transfers from {source} to {goal['destination']}, "
                      f"{recovery}no further prompts)? [y/N] ")
            if input(prompt).strip().lower() != "y":
                print("Goal cancelled. No motion requested.")
                return 0
        while True:
            try:
                result = transfer_one(node, choice, groups, labels, grasp, execute)
                break
            except NoGrasp as exc:
                if grasp != "graspgenx":
                    raise
                print(exc)
                if isinstance(exc, ObservationBlocked):
                    fresh, later = depth_scan(node, source=source, stamped=True)
                    if later <= previous_stamp:
                        raise RuntimeError("Stale depth after wrist observation.")
                    for area in {source, goal["destination"]}:
                        check_progress([g for g in groups if g[0] == area],
                                       [g for g in fresh if g[0] == area])
                    previous_stamp = later
                    if source == "green bin":
                        idx = int(choice["id"][1:])-1
                        group = groups[idx]
                        _, lo, hi = group
                        name = transfer_query(labels[idx], [*center(group), hi[2], hi[0]-lo[0], hi[1]-lo[1]], source)
                        if name not in pushed:
                            blocked.append((group, name))
                eligible[int(choice["id"][1:]) - 1] = []
                choice = select_next(goal, groups, eligible, infer)
                if choice is None:
                    if blocked:
                        # Only use the latest verified scan. IDs may have changed.
                        candidates = [(i, name) for old, name in blocked
                                      for i, g in enumerate(fresh) if g[0] == source
                                      and math.dist(center(g), center(old)) < .006]
                        if execute:
                            retry = recover(node, fresh, candidates, previous_stamp)
                            if retry:
                                groups, idx, previous_stamp, name = retry
                                pushed.add(name)
                                labels = [[] for _ in groups]
                                labels[idx] = [name]
                                eligible = labels.copy()
                                blocked = []
                                choice = {"id": f"D{idx+1}", "destination": goal["destination"]}
                                continue
                        else:
                            show_shifts(fresh, [i for i, _ in candidates])
                    raise RuntimeError("No remaining labeled candidate passed screening. Goal incomplete.") from exc
                show_selection(choice)
        if not execute:
            return verified
        picked = int(choice["id"][1:]) - 1
        if isinstance(result, MissedPick):
            print(f"Missed pick: {result.name} remained on {source}. Skipping for this goal.")
            missing.append(result.name)
            skipped.append(groups[picked])
            expected = current
            pending = [g for g in groups if g[0] == goal["destination"]]
            previous_stamp = max(previous_stamp, result.stamp)
            continue
        if isinstance(result, MissingObject):
            missing.append(result.name)
            print(f"Missing after release: {result.name}. Checking both areas before continuing.")
            pending = [g for g in groups if g[0] == goal["destination"]]
        elif result is True:
            verified += 1
            print(f"Verified transfer {verified}. Rescanning before the next decision.")
        else:
            return verified
        expected = [g for i, g in enumerate(groups) if g[0] == source and i != picked]
