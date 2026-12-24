"""Load an Isaac Sim scene headless on the pod, enable the ROS 2 bridge and press Play."""
import argparse, time
from pathlib import Path
from isaacsim import SimulationApp

REPO = Path(__file__).resolve().parents[1]
DEFAULT_USD = REPO / "classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd"

ap = argparse.ArgumentParser()
ap.add_argument("--usd", default=str(DEFAULT_USD))
args, _ = ap.parse_known_args()

app = SimulationApp({"headless": True})

# The ROS 2 bridge must finish starting (app.update) before the stage is opened,
# otherwise Isaac Sim 6.0 segfaults in omni.graph.core while loading this scene.
from isaacsim.core.utils.extensions import enable_extension
enable_extension("isaacsim.ros2.bridge")
app.update()

import omni.usd, omni.timeline
from isaacsim.core.utils.stage import is_stage_loading

if not omni.usd.get_context().open_stage(args.usd):
    raise SystemExit(f"could not open {args.usd}")
app.update()
while is_stage_loading():
    app.update()
for _ in range(30):
    app.update()
print(f"=== SCENE LOADED: {args.usd} ===", flush=True)

timeline = omni.timeline.get_timeline_interface()
timeline.play()
print("=== PLAYING (Ctrl+C to stop) ===", flush=True)

from pxr import UsdGeom, Gf
stage = omni.usd.get_context().get_stage()
traced = [stage.GetPrimAtPath("/World/"+path) for path in
    ["orange_ball","ur5e_robotiq/robotiq_85_left_finger_tip_link","ur5e_robotiq/robotiq_85_right_finger_tip_link"]]
trace = open("/tmp/ball_trace.txt", "w", buffering=1)
prev = -1.
last = time.time()
try:
    while app.is_running():
        app.update()
        now = timeline.get_current_time()
        if now - prev >= .03 and now < 1500:
            prev = now
            transforms = [UsdGeom.Xformable(p).ComputeLocalToWorldTransform(0) for p in traced]
            ball = transforms[0].ExtractTranslation()
            coords = [t.GetInverse().Transform(ball) for t in transforms[1:]]
            print(now, *ball, *coords[0], *coords[1], file=trace)
        if time.time() - last > 10:
            print(f"sim time {timeline.get_current_time():.1f} s", flush=True)
            last = time.time()
except KeyboardInterrupt:
    pass
timeline.stop()
app.close()
