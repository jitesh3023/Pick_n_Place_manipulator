"""Randomize all five tabletop objects."""
import math
import random
from functools import partial

import rclpy
from std_srvs.srv import SetBool

# Scene name: original XYZ (m), half-widths XY (m)
OBJECTS = {
    "red_cube": ((.50, -.20, .025), (.025, .025)),
    "blue_cube": ((.31, .29, .0255), (.025, .025)),
    "yellow_cylinder": ((.675, .075, .04), (.028, .028)),
    "orange_ball": ((.64, -.30, .031), (.0305, .0305)),
    "purple_block": ((.30, -.325, .023), (.0475, .0225)),
}
SERVICE = "/ground_truth/reset_objects"
# Object centers in world metres. Leave room for the widest block and bin.
X_RANGE = (.24, .71)
Y_RANGE = (-.45, .165)
BAND = .105
REGIONS = {"interior": 30, "left": 3, "right": 3, "bottom": 3, "top": 3,
           "bottom_left": 2, "bottom_right": 2, "top_left": 2, "top_right": 2}


def reset_service(region):
    return SERVICE if region is None else f"{SERVICE}/{region}"


def region_for(x, y):
    # Conservative sampling filter around the base. MTC still checks each plan.
    if not (.30 <= math.hypot(x, y) <= .74 and
            X_RANGE[0] <= x <= X_RANGE[1] and Y_RANGE[0] <= y <= Y_RANGE[1]):
        return None
    horizontal = "left" if x < X_RANGE[0]+BAND else "right" if x > X_RANGE[1]-BAND else ""
    vertical = "bottom" if y < Y_RANGE[0]+BAND else "top" if y > Y_RANGE[1]-BAND else ""
    return "_".join(filter(None, (vertical, horizontal))) or "interior"


def sample_axis(bounds, low, high, region):
    a, b = bounds
    if region is None:
        return random.uniform(a, b)
    if low in region:
        return random.uniform(a, a+BAND)
    if high in region:
        return random.uniform(b-BAND, b)
    return random.uniform(a+BAND, b-BAND)


def layout(blocked, region=None):
    if region == "original":
        if any(blocked(*xyz, *half) for xyz, half in OBJECTS.values()):
            return None
        return {name: xyz for name, (xyz, _) in OBJECTS.items()}

    targets = {}
    for name, ((_, _, z), (hx, hy)) in OBJECTS.items():
        requested = region if name == "red_cube" else None
        for _ in range(100):
            x = sample_axis(X_RANGE, "left", "right", requested)
            y = sample_axis(Y_RANGE, "bottom", "top", requested)
            actual = region_for(x, y)
            if actual is None or (requested and actual != requested):
                continue
            for other, (ox, oy, _) in targets.items():
                dx, dy = OBJECTS[other][1]
                gap = .05 if "red_cube" in (name, other) else .015
                if abs(x-ox) < hx+dx+gap and abs(y-oy) < hy+dy+gap:
                    break
            else:
                if not blocked(x, y, z, hx, hy):
                    targets[name] = (x, y, z)
                    break
        else:
            return None
    return targets

def start():
    """Called by cloud/run_scene.py inside Isaac, on the simulation thread."""
    import carb
    from isaacsim.core.experimental.prims import RigidPrim
    from omni.physx import get_physx_scene_query_interface
    from rclpy.signals import SignalHandlerOptions

    query = get_physx_scene_query_interface()
    bodies = {name: RigidPrim(f"/World/{name}") for name in OBJECTS}
    moving = {f"/World/{name}" for name in OBJECTS}

    def blocked(x, y, z, hx, hy):
        hits = []

        def check(hit):
            if hit.rigid_body not in moving:
                hits.append(hit.collision)
            return True

        query.overlap_box(carb.Float3(hx+.01, hy+.01, z+.01),
                          carb.Float3(x, y, z+.011), carb.Float4(0, 0, 0, 1), check, False)
        return bool(hits)

    def place(request, response, *, region=None):
        # The service name selects the layout.
        targets = layout(blocked, region)
        if not targets:
            response.message = "No clear layout. Scene unchanged."
            return response
        lift = 0. if region == "original" else .01
        for name, (x, y, z) in targets.items():
            bodies[name].set_world_poses([[x, y, z+lift]], [[1., 0., 0., 0.]])
            bodies[name].set_velocities([[0., 0., 0.]], [[0., 0., 0.]])
        response.success = True
        response.message = "\n".join(
            f"{name} target ({x:.4f}, {y:.4f}, {z:.4f}) m"
            for name, (x, y, z) in targets.items())
        return response

    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("object_reset")
    node.create_service(SetBool, SERVICE, place)
    for region in ("original", *REGIONS):
        node.create_service(SetBool, reset_service(region), partial(place, region=region))
    return node

def main():
    rclpy.init()
    node = rclpy.create_node("randomize_object")
    try:
        client = node.create_client(SetBool, SERVICE)
        if not client.wait_for_service(timeout_sec=5):
            raise SystemExit(f"{SERVICE} unavailable. Check Isaac is running the updated scene.")
        future = client.call_async(SetBool.Request(data=True))
        rclpy.spin_until_future_complete(node, future, timeout_sec=10)
        if not future.done():
            raise SystemExit("Request timed out. Check live poses before retrying.")
        result = future.result()
        if not result.success:
            raise SystemExit(result.message)
        print(result.message)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()

if __name__ == "__main__":
    main()
