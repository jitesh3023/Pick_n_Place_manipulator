"""Load an Isaac Sim scene headless on the pod, enable the ROS 2 bridge and press Play."""
import argparse, sys, time
from pathlib import Path
from isaacsim import SimulationApp

REPO = Path(__file__).resolve().parents[1]
DEFAULT_USD = REPO / "classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd"

ap = argparse.ArgumentParser()
ap.add_argument("--usd", default=str(DEFAULT_USD))
args, _ = ap.parse_known_args()

app = SimulationApp({"headless": True, "limit_cpu_threads": 12})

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
guard = None
if Path(args.usd).resolve() == DEFAULT_USD.resolve():
    from wall_guard import install, publish_status
    sys.path.insert(0, str(REPO))
    from VLA_Learning import randomize_object
    from wrist_camera import add_wrist_camera
    guard = install(omni.usd.get_context().get_stage())
    publish_status("starting")
    print("=== WALL GUARD: installed ===", flush=True)
    stage = omni.usd.get_context().get_stage()
    add_wrist_camera(stage)
    print("=== WRIST CAMERA: /wrist_camera ===", flush=True)

    # Share the joint-state graph's simulation clock and ROS context.
    import omni.graph.core as og
    import usdrt
    from pxr import Usd

    keys = og.Controller.Keys
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        og.Controller.edit("/Graph/ROS_JointStates", {
            keys.CREATE_NODES: [
                ("ObjectPose", "isaacsim.core.nodes.IsaacComputeTransformTree"),
                ("PublishPose", "isaacsim.ros2.bridge.ROS2PublishTransformTree"),
            ],
            keys.SET_VALUES: [
                ("ObjectPose.inputs:targetPrims", [usdrt.Sdf.Path(f"/World/{name}")
                                                  for name in randomize_object.OBJECTS]),
                ("PublishPose.inputs:topicName", "/ground_truth/objects"),
            ],
            keys.CONNECT: [
                ("/Graph/ROS_JointStates/OnPlaybackTick.outputs:tick", "ObjectPose.inputs:execIn"),
                ("ObjectPose.outputs:execOut", "PublishPose.inputs:execIn"),
                ("/Graph/ROS_JointStates/ReadSimTime.outputs:simulationTime", "PublishPose.inputs:timeStamp"),
                ("/Graph/ROS_JointStates/Context.outputs:context", "PublishPose.inputs:context"),
                *[(f"ObjectPose.outputs:{field}", f"PublishPose.inputs:{field}")
                  for field in ("parentFrames", "childFrames", "translations", "orientations")],
            ],
        })
for _ in range(30):
    app.update()
print(f"=== SCENE LOADED: {args.usd} ===", flush=True)

timeline = omni.timeline.get_timeline_interface()
timeline.play()
print("=== PLAYING (Ctrl+C to stop) ===", flush=True)

object_node = randomize_object.start() if guard else None
last = time.monotonic()
window_start = last
window_sim = timeline.get_current_time()
heartbeat = last_step = 0
try:
    while app.is_running():
        app.update()
        if guard:
            if guard.reason:
                timeline.pause()
                publish_status("stopped")
                # A paused trajectory must never resume on a Play command.
                while app.is_running():
                    time.sleep(.2)
            if guard.steps:
                randomize_object.rclpy.spin_once(object_node, timeout_sec=0.)
            if guard.steps > last_step and time.monotonic() - heartbeat > .2:
                publish_status("active")
                heartbeat, last_step = time.monotonic(), guard.steps
        now = time.monotonic()
        if now - last > 10:
            sim = timeline.get_current_time()
            print(f"sim time {sim:.1f} s", flush=True)
            last = now
            elapsed = now - window_start
            if elapsed >= 120:
                print(f"=== Isaac speed: {(sim - window_sim) / elapsed:.3f}x over {elapsed:.1f}s ===", flush=True)
                window_start, window_sim = now, sim
except KeyboardInterrupt:
    pass
if guard:
    publish_status("stopped")
    object_node.destroy_node()
    randomize_object.rclpy.try_shutdown()
timeline.stop()
app.close()
