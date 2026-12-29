"""Randomize all five tabletop objects or restore their starting poses."""
import argparse
import random

import rclpy
from std_srvs.srv import SetBool

# Scene name          original XYZ (m)       half-widths XY (m)
OBJECTS = {
    "red_cube":        ((.50, -.20, .025),    (.025, .025)),
    "blue_cube":       ((.31, .29, .0255),    (.025, .025)),
    "yellow_cylinder": ((.675, .075, .04),    (.028, .028)),
    "orange_ball":     ((.64, -.30, .031),    (.0305, .0305)),
    "purple_block":    ((.30, -.325, .023),   (.0475, .0225)),
}
SERVICE = "/ground_truth/reset_objects"
X_RANGE = (.30, .68)
Y_RANGE = (-.32, .09)


def layout(randomize, blocked):
    """Choose all five destinations before moving anything."""
    targets = {}
    for name, (home, (hx, hy)) in OBJECTS.items():
        x, y, z = home
        for _ in range(100 if randomize else 1):
            if randomize:
                x = random.uniform(*X_RANGE)
                y = random.uniform(*Y_RANGE)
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

    def place(request, response):
        targets = layout(request.data, blocked)
        if not targets:
            response.message = "No clear layout. Scene unchanged."
            return response
        for name, (x, y, z) in targets.items():
            bodies[name].set_world_poses([[x, y, z+.01]], [[1., 0., 0., 0.]])
            bodies[name].set_velocities([[0., 0., 0.]], [[0., 0., 0.]])
        response.success = True
        response.message = "\n".join(
            f"{name} target ({x:.4f}, {y:.4f}, {z:.4f}) m"
            for name, (x, y, z) in targets.items())
        return response

    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("object_reset")
    node.create_service(SetBool, SERVICE, place)
    return node


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="Restore all starting positions")
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node("randomize_object")
    try:
        client = node.create_client(SetBool, SERVICE)
        if not client.wait_for_service(timeout_sec=5):
            raise SystemExit(f"{SERVICE} unavailable. Check Isaac is running the updated scene.")
        future = client.call_async(SetBool.Request(data=not args.reset))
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
