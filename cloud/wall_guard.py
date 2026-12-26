"""Isaac-only UR5e/bin contact watchdog. SI units, one report per physics step."""
import math
import os
from pathlib import Path
import time

ROBOT = "/World/ur5e_robotiq/"
BIN = "/World/green_bin/"
TIPS = {ROBOT + f"robotiq_85_{side}_finger_tip_link" for side in ("left", "right")}
# Axis and coordinate of each interior plane.
FACES = {"left": (0, .39), "right": (0, .71), "front": (1, .26), "back": (1, .48)}
STATUS = Path("/tmp/ur5e-isaac-wall-guard")
MAX_FORCE = 2.0
MAX_DEPTH = .0005
MAX_DURATION = .10


class ContactGuard:
    def __init__(self):
        self.reason = ""
        self.elapsed = 0.
        self.free = 0.
        self.dt = None
        self.impulse = 0.
        self.touched = False
        self.steps = 0

    def stop(self, reason):
        if not self.reason:
            self.reason = reason
            print(f"=== WALL GUARD STOP: {reason} ===", flush=True)

    def step(self, dt):
        if not math.isfinite(dt) or dt <= 0:
            self.stop("invalid physics timestep")
            return
        if self.dt and not self.touched:
            self.free += self.dt
            if self.free >= .05:
                self.elapsed = 0.
        self.dt = dt
        self.steps += 1
        self.impulse = 0.
        self.touched = False

    def contact(self, link, side, position, normal, impulse, separation):
        if self.reason:
            return
        if not self.dt or not all(map(math.isfinite, (*position, *normal, *impulse, separation))):
            return self.stop("missing or invalid physics feedback")
        magnitude = math.hypot(*impulse)
        if separation > 0 and magnitude == 0:
            return
        if link not in TIPS or side not in FACES:
            return self.stop(f"forbidden contact {link} / {side}")
        axis, plane = FACES[side]
        if (abs(position[axis] - plane) > .001 or abs(normal[axis]) < .98
                or not .012 <= position[2] <= .093):
            return self.stop(f"rim or exterior contact on {side}")
        if not self.touched:
            self.elapsed += self.dt
            self.free = 0.
            self.touched = True
        self.impulse += magnitude
        force = self.impulse / self.dt
        if force > MAX_FORCE or -separation > MAX_DEPTH or self.elapsed > MAX_DURATION + 1e-9:
            self.stop(f"{link} / {side}: {force:.2f} N, {max(0., -separation)*1000:.3f} mm penetration, {self.elapsed:.3f} s")
        elif self.elapsed == self.dt and force > 0:
            print(f"=== WALL GUARD: light contact {link} / {side} ===", flush=True)


def install(stage):
    from pxr import PhysxSchema, PhysicsSchemaTools, Usd, UsdPhysics
    from omni.physx import get_physx_interface, get_physx_simulation_interface

    guard = ContactGuard()
    bodies = {str(p.GetPath()): p for p in stage.Traverse()
              if str(p.GetPath()).startswith(ROBOT) and p.HasAPI(UsdPhysics.RigidBodyAPI)}
    if not TIPS.issubset(bodies) or not all(stage.GetPrimAtPath(BIN + s) for s in FACES):
        raise RuntimeError("Missing robot fingertips or bin walls")
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for prim in bodies.values():
            PhysxSchema.PhysxContactReportAPI.Apply(prim).CreateThresholdAttr().Set(0.)

    def reports(headers, data):
        try:
            for h in headers:
                if not h.num_contact_data:
                    continue
                paths = [str(PhysicsSchemaTools.intToSdfPath(i)) for i in
                         (h.actor0, h.actor1, h.collider0, h.collider1)]
                link = next((p for p in paths[:2] if p.startswith(ROBOT)), None)
                wall = next((p for p in paths[2:] if p.startswith(BIN)), None)
                if link and wall:
                    for i in range(h.contact_data_offset, h.contact_data_offset + h.num_contact_data):
                        c = data[i]
                        guard.contact(link, wall[len(BIN):], tuple(c.position), tuple(c.normal),
                                      tuple(c.impulse), c.separation)
        except Exception as exc:
            guard.stop(f"contact report error: {exc}")

    guard.subscriptions = (get_physx_interface().subscribe_physics_step_events(guard.step),
                           get_physx_simulation_interface().subscribe_contact_report_events(reports))
    return guard


def publish_status(state):
    tmp = STATUS.with_suffix(f".{os.getpid()}")
    tmp.write_text(f"{state} {os.getpid()} {time.monotonic()}\n")
    tmp.replace(STATUS)
