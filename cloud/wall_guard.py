"""Isaac-only UR5e/bin contact watchdog. SI units, one report per physics step."""
import fcntl
import json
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
MAX_PUSH_FORCE = 7.0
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
        self.teleop_lock = None
        self.last_warning = -math.inf

    def keyboard_active(self):
        # Only a live keyboard process for this Isaac instance holds the lock.
        if self.teleop_lock is None:
            return False
        try:
            fcntl.flock(self.teleop_lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(self.teleop_lock, fcntl.LOCK_UN)
        return False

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

    def contact(self, link, side, position, normal, impulse, separation, *, pushing=False):
        if self.reason:
            return
        if not self.dt or not all(map(math.isfinite, (*position, *normal, *impulse, separation))):
            return self.stop("missing or invalid physics feedback")
        magnitude = math.hypot(*impulse)
        if separation > 0 and magnitude == 0:
            return
        if (not pushing and link.startswith(ROBOT + "robotiq_85_")
                and self.keyboard_active()):
            now = time.monotonic()
            if now - self.last_warning >= 1.:
                print(f"=== TELEOP BIN CONTACT {link} / {side} "
                      f"{magnitude/self.dt:.2f} N ===", flush=True)
                self.last_warning = now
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


class PushGuard:
    """One Isaac-only contact window, tied to a task request and simulator PID."""
    def __init__(self, guard):
        self.guard = guard
        self.request = Path(f"/tmp/ur5e-push-{os.getpid()}.json")
        self.status = self.request.with_suffix(".status")
        self.token = ""
        self.peak = self.duration = self.impulse = 0.
        self.actor = None
        self.next_poll = 0.

    def step(self, dt):
        self.guard.step(dt)
        self.impulse = 0.
        now = time.monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + .05
        try:
            if self.request.exists():
                msg = json.loads(self.request.read_text())
                if not 0 <= now-msg["stamp"] < 2.:
                    return self.guard.stop("push supervision lost")
                if not self.token:
                    self.token = msg["token"]
                    self.actor = None
                    self.peak = self.duration = 0.
                    self.bounds = msg["bounds"]
                if msg["token"] != self.token:
                    return self.guard.stop("push session changed")
            else:
                self.token = ""
            tmp = self.status.with_suffix(".tmp")
            tmp.write_text(json.dumps([now, self.token, self.peak, self.duration]))
            tmp.replace(self.status)
        except Exception as exc:
            self.guard.stop(f"push monitor failure: {exc}")

    def contact(self, link, actor, position, impulse, separation):
        if not self.token:
            return
        dt = self.guard.dt
        if not dt or not all(map(math.isfinite, (*position, *impulse, separation))):
            return self.guard.stop("invalid object feedback")
        magnitude = math.hypot(*impulse)
        if not magnitude and separation >= 0:
            return
        lo, hi = self.bounds
        if (link not in TIPS or self.actor not in (None, actor)
                or any(not a-.005 <= x <= b+.005 for a, x, b in zip(lo, position, hi))):
            return self.guard.stop(f"unexpected push contact {link} / {actor}")
        self.actor = actor
        if not self.impulse and magnitude:
            self.duration += dt
        self.impulse += magnitude
        if self.impulse/dt > self.peak:
            print(f"=== push force {self.impulse/dt:.3f} N at {position}, separation {separation}, {link} ===", flush=True)
        self.peak = max(self.peak, self.impulse/dt)
        if self.peak > MAX_PUSH_FORCE or separation < -.001 or self.duration > 6.:
            self.status.write_text(json.dumps([time.monotonic(), self.token, self.peak, self.duration]))
            self.guard.stop(f"push limit {actor}: {self.peak:.2f} N, {self.duration:.3f} s, separation {separation:.5f} m")


def install(stage):
    from pxr import PhysxSchema, PhysicsSchemaTools, Usd, UsdPhysics
    from omni.physx import get_physx_interface, get_physx_simulation_interface

    guard = ContactGuard()
    guard.teleop_lock = Path(f"/tmp/ur5e-keyboard-{os.getpid()}.lock").open("a")
    push = PushGuard(guard)
    objects = {str(p.GetPath()) for p in stage.Traverse()
               if p.HasAPI(UsdPhysics.RigidBodyAPI) and not str(p.GetPath()).startswith(ROBOT)}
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
                actor = next((p for p in paths[:2] if p in objects), None)
                if link and actor and not wall and push.token:
                    for i in range(h.contact_data_offset, h.contact_data_offset + h.num_contact_data):
                        c = data[i]
                        push.contact(link, actor, tuple(c.position), tuple(c.impulse), c.separation)
                if link and wall:
                    for i in range(h.contact_data_offset, h.contact_data_offset + h.num_contact_data):
                        c = data[i]
                        guard.contact(link, wall[len(BIN):], tuple(c.position), tuple(c.normal),
                                      tuple(c.impulse), c.separation, pushing=bool(push.token))
        except Exception as exc:
            guard.stop(f"contact report error: {exc}")

    guard.subscriptions = (get_physx_interface().subscribe_physics_step_events(push.step),
                           get_physx_simulation_interface().subscribe_contact_report_events(reports))
    return guard


def publish_status(state):
    tmp = STATUS.with_suffix(f".{os.getpid()}")
    tmp.write_text(f"{state} {os.getpid()} {time.monotonic()}\n")
    tmp.replace(STATUS)
