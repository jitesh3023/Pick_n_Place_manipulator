"""Plan or confirm exactly one selected Isaac Sim transfer."""
import json

from conversation import call, state
from inventory import detector_name
from verification import MissingDetection, verify_placement
from dataclasses import dataclass


@dataclass(frozen=True)
class MissingObject:
    name: str


def transfer_query(names, bounds, source):
    # Keep the scene's specialized detector and gripper profiles for familiar
    # shapes, without restricting discovery to a catalog of object names.
    _, _, top, width, depth = bounds
    height = top - (.010 if source == "green bin" else 0.)
    colors = {word for name in names for word in name.split()
              if word in {"red", "blue", "pink", "purple", "magenta", "orange", "yellow"}}
    if len(colors) == 1:
        color = colors.pop()
        short, long = sorted((width, depth))
        if color in ("purple", "magenta", "pink") and .075 < long < .115 and .03 < short < .06:
            return "purple block"
        if color in ("red", "blue") and .04 < short <= long < .06 and abs(height-.05) < .006:
            return color + " cube"
        if color == "yellow" and abs(height-.08) < .01 and .035 < short <= long < .065:
            return "yellow cylinder"
        if color == "orange" and abs(height-.061) < .008 and .04 < short <= long < .075:
            return "orange sphere"
    queries = {detector_name(label) for label in names}
    if len(queries) != 1:
        raise ValueError("Conflicting labels for the selected object. No transfer requested.")
    return queries.pop()


class NoGrasp(RuntimeError):
    """Screening or planning explicitly stopped before motion."""


class ObservationBlocked(NoGrasp):
    """Observation finished and the empty hand returned home without a pick."""


def no_motion_failure(message):
    return ((message.startswith("GraspGenX ") and message.endswith(
                "and screen adapted grasps. No motion requested."))
            or message.endswith("No collision-free wrist observation pose. Object reported as blocked.")
            or (message.startswith("No valid GraspGenX pose for ")
             and message.endswith("after 3 detections. No motion requested."))
            or (message.startswith("GraspGenX ") and "no complete plan returned (planning budget " in message
                and message.endswith("No movement requested. Check /tmp/pick-task.log for rejected paths.")))


def submit(node, instruction, plan_only):
    from ur5e_robotiq_pick_place.srv import PickPlace
    request = PickPlace.Request(instruction=instruction, plan_only=plan_only)
    reply = call(node, PickPlace, "/pick_place", request, 900)
    if not reply.success:
        if reply.message.endswith("Observation complete, home and empty. Object reported as blocked."):
            raise ObservationBlocked(reply.message)
        if no_motion_failure(reply.message):
            raise NoGrasp(reply.message)
        raise RuntimeError(reply.message)
    print(reply.message)


def transfer_one(node, choice, groups, labels, grasp, execute):
    index = int(choice["id"][1:]) - 1
    source, lo, hi = groups[index]
    bounds = [float(x) for x in ((lo[0]+hi[0])/2, (lo[1]+hi[1])/2, hi[2],
                                  hi[0]-lo[0], hi[1]-lo[1])]
    name = transfer_query(labels[index], bounds, source)
    destination = choice["destination"]
    if (source, destination) not in (("table", "green bin"), ("green bin", "table")):
        raise ValueError("Invalid source or destination.")
    instruction = "inventory_transfer " + json.dumps(dict(
        name=name, destination=destination, grasp=grasp, bounds=bounds))
    print(f"Transfer ({grasp}): {choice['id']} {name} from {source} to {destination}")
    if execute:
        before = state(node)
        if before["moveit_attached"] or not abs(before["knuckle_rad"]) < .02:
            raise RuntimeError("One transfer requires an open, empty gripper.")
    if not execute and grasp == "graspgenx":
        from wrist_refinement import preview_wrist
        preview_wrist(node, bounds=bounds)
    submit(node, instruction, plan_only=not execute)
    if execute:
        after = state(node)
        if after["moveit_attached"] or not abs(after["knuckle_rad"]) < .02:
            raise RuntimeError("Release unconfirmed. Inspect the gripper before continuing.")
        print("Checking placement with fresh RGB and depth...")
        for attempt in range(2):
            try:
                return verify_placement(node, name, destination, groups, index)
            except MissingDetection:
                if attempt:
                    return MissingObject(name)
                print(f"{name} not detected. Rechecking without moving.")
            except (RuntimeError, ValueError, TimeoutError) as exc:
                print(f"Placement unverified after execution: {exc}")
                return False
