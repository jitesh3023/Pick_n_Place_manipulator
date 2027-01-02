"""Interactive client for the simulated UR5e. Run from a separate pod terminal."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and "--ros" not in sys.argv:
    os.execvp("bash", ["bash", str(ROOT / "cloud/start_task.sh"), "cli"])

import rclpy
from controller_manager_msgs.srv import ListControllers
from rclpy.qos import qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from rcl_interfaces.msg import Log
from rcl_interfaces.srv import GetParameters
from moveit_msgs.srv import GetPlanningScene
from moveit_msgs.msg import PlanningSceneComponents
from ur5e_robotiq_pick_place.srv import PickPlace
from ur5e_robotiq_perception.srv import DetectObject

HELP = """
  pick the red cube and place it in the green bin     Run a task
  plan pick the red cube and put it at 0.5 -0.2       Plan without moving
  models    Show available detectors
  model dino / model florence    Switch while idle
  status    Check simulation, perception and controllers
  clear_map Rebuild the depth map while idle, keeping the Isaac scene
  reset     Reload the saved scene and restart the ROS nodes
  help      Show examples
  exit      Leave the simulation running
"""
MODES = ("motion", "vision", "task")


def tmux(*args):
    return subprocess.check_output(["tmux", *args], text=True).strip()


def running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


MODELS = {"dino": "IDEA-Research/grounding-dino-tiny",
          "florence": "florence-community/Florence-2-base"}


def restart_window(name, package):
    """Replace only a verified managed window. Keep the simulator running."""
    panes = tmux("list-panes", "-t", f"=sim:={name}", "-F",
                 "#{pane_id} #{pane_pid} #{pane_start_command}").splitlines()
    if len(panes) != 1 or f"cloud/start_task.sh {name}" not in panes[0]:
        raise RuntimeError(f"Expected a dedicated sim:{name} window. See README step 5.")
    pane, pid, _ = panes[0].split(maxsplit=2)
    processes = subprocess.check_output(["ps", "--sid", pid, "-o", "args="], text=True)
    if pane == os.getenv("TMUX_PANE") or f"ros2 launch ur5e_robotiq_{package}" not in processes:
        raise RuntimeError(f"Could not verify sim:{name}.")
    tmux("send-keys", "-t", pane, "C-c")
    deadline = time.monotonic() + 45
    while running(pid) or pane in tmux("list-panes", "-s", "-t", "=sim", "-F", "#{pane_id}").splitlines():
        if time.monotonic() > deadline:
            raise RuntimeError(f"{name} window did not exit. Check tmux before restarting.")
        time.sleep(.25)
    tmux("new-window", "-d", "-t", "sim:", "-n", name, "-c", str(ROOT),
         f"bash cloud/start_task.sh {name} >/tmp/pick-{name}.log 2>&1")


def restart(clock_active):
    with open("/tmp/ur5e-pick-cli.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another task or reset is in progress.") from None
        _restart_windows(clock_active)


def _restart_windows(clock_active):
    # Verify the project processes before sending Ctrl+C to any pane.
    panes = {}
    # A window launched with a command exits on Ctrl+C. Its bash process
    # may still be cleaning up after the child stops and cannot accept input.
    dedicated = set(tmux("list-panes", "-s", "-t", "=sim", "-F",
                         "#{?pane_start_command,#{pane_id},}").splitlines())
    for row in tmux("list-panes", "-s", "-t", "=sim", "-F",
                    "#{window_name} #{pane_id} #{pane_pid}").splitlines():
        name, pane, pid = row.rsplit(" ", 2)
        if name not in (*MODES, "isaac", "grasps"):
            continue
        if name in panes or pane == os.getenv("TMUX_PANE"):
            raise RuntimeError("Use a separate terminal and one pane per project window.")
        signature = "cloud/run_scene.py"
        if name == "grasps":
            signature = "VLM_Planner/grasp_preview.py"
        elif name != "isaac":
            signature = f"ur5e_robotiq_{dict(motion='moveit_config', vision='perception', task='pick_place')[name]}"
        processes = subprocess.check_output(
            ["ps", "--sid", pid, "-o", "pid=,args="], text=True)
        matches = [line.split()[0] for line in processes.splitlines()
                   if signature in line and ("ros2 launch" in line or name in ("isaac", "grasps"))]
        if not matches or (name == "isaac" and "--usd" in processes):
            raise RuntimeError(f"Unexpected {name} process. Use README steps 3–7.")
        panes[name] = (pane, pid, matches)
    modes = (*MODES, "grasps") if "grasps" in panes else MODES
    if len(panes) != len(modes) + 1:
        raise RuntimeError("Expected sim windows isaac, motion, vision and task. Check README steps 3–5.")
    # Keep the session alive even if all foreground commands exit.
    guard = tmux("new-window", "-dP", "-F", "#{pane_id}", "-t", "sim:",
                 "-n", "resetting", "sleep 600")
    try:
        for name in (*reversed(modes), "isaac"):
            pane, pid, matches = panes[name]
            print("Stopping", name, flush=True)
            tmux("send-keys", "-t", pane, "C-c")
            deadline = time.monotonic() + 60
            while any(map(running, matches)) or (pane in dedicated and running(pid)):
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{name} did not stop. Check tmux before restarting.")
                time.sleep(.5)
            time.sleep(1)
        for name in ("isaac", *modes):
            pane, pid, _ = panes[name]
            command = ("bash cloud/start_cloud.sh" if name == "isaac" else
                       f"bash cloud/start_task.sh {name} >/tmp/pick-{name}.log 2>&1")
            if running(pid):
                # Older installations launched the simulator in an interactive shell.
                if (os.getpgid(int(pid)) != int(pid) or
                        tmux("display-message", "-p", "-t", pane, "#{pane_current_command}") != "bash"):
                    raise RuntimeError(f"Check the {name} window manually.")
                tmux("send-keys", "-t", pane, "-l", f"cd {ROOT} && {command}")
                tmux("send-keys", "-t", pane, "Enter")
            else:
                tmux("new-window", "-d", "-t", "sim:", "-n", name, "-c", str(ROOT), command)
            if name == "isaac":
                print("Waiting for the Isaac clock. Startup can take several minutes.", flush=True)
                if not clock_active(240):
                    raise RuntimeError("No simulation clock. Check /tmp/scene.log and README step 5.")
    finally:
        tmux("kill-pane", "-t", guard)


class Robot:
    def __init__(self):
        self.node = rclpy.create_node("pick_prompt")
        self.pick = self.node.create_client(PickPlace, "/pick_place")
        self.params = self.node.create_client(GetParameters, "/object_detector/get_parameters")
        self.detect = self.node.create_client(DetectObject, "/detect_object")
        self.scene = self.node.create_client(GetPlanningScene, "/get_planning_scene")
        self.controllers = self.node.create_client(ListControllers, "/controller_manager/list_controllers")

    def clock_active(self, timeout):
        stamps = []
        sub = self.node.create_subscription(Clock, "/clock", lambda m: stamps.append(m.clock),
                                            qos_profile_sensor_data)
        try:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                rclpy.spin_once(self.node, timeout_sec=.3)
                if len(stamps) >= 2 and stamps[-1] != stamps[0]:
                    return True
            return False
        finally:
            self.node.destroy_subscription(sub)

    def active_controllers(self):
        active = set()
        if self.controllers.wait_for_service(timeout_sec=2):
            f = self.controllers.call_async(ListControllers.Request())
            rclpy.spin_until_future_complete(self.node, f, timeout_sec=3)
            if f.done():
                active = {c.name for c in f.result().controller if c.state == "active"}
        return active

    def status(self):
        clock = self.clock_active(3)
        active = self.active_controllers()
        checks = {"Isaac clock": clock, "Vision service": self.detect.wait_for_service(timeout_sec=2),
                  "Pick and place": self.pick.wait_for_service(timeout_sec=2)}
        checks["MoveIt planning scene"] = self.scene.wait_for_service(timeout_sec=2)
        for name in ("arm_controller", "gripper_controller", "joint_state_broadcaster"):
            checks[name] = name in active
        for name, ready in checks.items():
            print(f"  {name:26} {'ready' if ready else 'unavailable'}")
        if checks["Vision service"]:
            print("  Active detector           " + self.active_model())
        return all(checks.values())

    def active_model(self):
        if self.params.wait_for_service(timeout_sec=1):
            f = self.params.call_async(GetParameters.Request(names=["model_id"]))
            rclpy.spin_until_future_complete(self.node, f, timeout_sec=2)
            if f.done() and f.result().values:
                return f.result().values[0].string_value
        return "unknown"

    def switch_model(self, args):
        key = args[0].lower() if args else ""
        if key not in MODELS:
            for alias, model_id in MODELS.items():
                print(f"  model {alias:10} {model_id}")
            return
        if self.active_model() == MODELS[key]:
            print("Already running", MODELS[key])
            return
        if input(f"Robot idle? Restart vision with {MODELS[key]}? [y/N] ").lower() not in ("y", "yes"):
            return
        tmux("set-environment", "-t", "=sim", "PICK_VLM", MODELS[key])
        restart_window("vision", "perception")
        print("Loading detector…", flush=True)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            time.sleep(1)
            if self.detect.service_is_ready() and self.active_model() == MODELS[key]:
                print("Ready —", MODELS[key])
                return
        print("Detector unavailable. Inspect /tmp/pick-vision.log and README step 5.")

    def read_map(self):
        if not self.scene.wait_for_service(timeout_sec=2):
            return None
        request = GetPlanningScene.Request()
        request.components.components = (PlanningSceneComponents.OCTOMAP |
                                         PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS)
        future = self.scene.call_async(request)
        rclpy.spin_until_future_complete(self.node, future, timeout_sec=4)
        if not future.done():
            self.scene.remove_pending_request(future)
            return None
        scene = future.result().scene
        if scene.robot_state.attached_collision_objects:
            raise RuntimeError("An object is attached. Finish the task before clearing the map.")
        return scene.world.octomap.octomap

    def clear_map(self):
        if not self.clock_active(3) or self.read_map() is None:
            raise RuntimeError("Check the Isaac clock and MoveIt service with status.")
        print("This restarts MoveIt and controllers. Detected objects will need redetection.")
        if input("Robot idle and gripper empty? Rebuild map? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Map refresh cancelled.")
            return
        print("Restarting the motion window…", flush=True)
        restart_window("motion", "moveit_config")
        print("Waiting for controllers and a new depth map…", flush=True)
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            time.sleep(1)
            if not {"arm_controller", "gripper_controller", "joint_state_broadcaster"} <= self.active_controllers():
                continue
            tree = self.read_map()
            if tree is not None and len(tree.data) > 0 and tree.resolution > 0:
                print(f"OctoMap rebuilt at {tree.resolution * 100:g} cm resolution. Try plan before moving.")
                return
        raise RuntimeError("Map or controllers unavailable. Check /tmp/pick-motion.log before moving.")

    def progress(self, log):
        if log.name == "pick_place" and "added to planning scene as" in log.msg:
            self.report("Located " + log.msg.split(" at (")[0])
        elif log.name == "pick_place_mtc" and "Calling Planner" in log.msg:
            self.report("MoveIt is searching for a collision-free path")
        elif not self.plan_only and log.name in ("arm_controller", "gripper_controller"):
            if "Accepted new action goal" in log.msg:
                self.report("Executing with " + log.name)

    def report(self, stage):
        if stage != self.stage:
            self.stage = stage
            print(f"[{time.monotonic() - self.started:.0f}s] {stage}", flush=True)

    def run(self, text, plan):
        if not self.pick.wait_for_service(timeout_sec=3):
            print("Pick service unavailable. Check status and README step 5.")
            return
        self.started = time.monotonic()
        self.stage = None
        self.plan_only = plan
        self.report("Requesting a plan only" if plan else "Requesting pick and place")
        sub = self.node.create_subscription(Log, "/rosout", self.progress, qos_profile_sensor_data)
        try:
            request = PickPlace.Request(instruction=text, plan_only=plan)
            future = self.pick.call_async(request)
            while not future.done():
                rclpy.spin_until_future_complete(self.node, future, timeout_sec=10)
                if not future.done():
                    print(f"[{time.monotonic() - self.started:.0f}s] Waiting for /pick_place…", flush=True)
                    if not self.pick.service_is_ready():
                        print("Service disconnected. Outcome unknown. Check status before retrying.")
                        self.pick.remove_pending_request(future)
                        return
            result = future.result()
        finally:
            self.node.destroy_subscription(sub)
        print("Success —" if result.success else "Failed —", result.message)

    def prompt(self):
        print("\nUR5e  ·  Isaac Sim  ·  Pick and place")
        self.status()
        print(HELP)
        while True:
            line = input("robot> ").strip()
            if not line:
                continue
            cmd, *args = line.split(maxsplit=1)
            cmd = cmd.lower()
            if cmd in ("exit", "quit"):
                return
            if cmd == "status":
                self.status()
            elif cmd in ("model", "models", "clear_map", "pick", "please", "plan", "execute"):
                with open("/tmp/ur5e-pick-cli.lock", "a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        print("Another prompt is busy. Wait for it to finish.")
                        continue
                    if cmd in ("models", "model"):
                        try:
                            self.switch_model(args if cmd == "model" else [])
                        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
                            print("Switch failed —", exc)
                    elif cmd == "clear_map":
                        try:
                            self.clear_map()
                        except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
                            print("Map refresh failed —", exc)
                    elif cmd in ("pick", "please"):
                        self.run(line, False)
                    elif args:
                        self.run(args[0], cmd == "plan")
                    else:
                        print(HELP)
            elif cmd == "reset":
                if input("Discard the current scene and restart? [y/N] ").strip().lower() in ("y", "yes"):
                    restart(self.clock_active)
                    print("Scene restarted. Waiting for ROS services…")
                    self.detect.wait_for_service(timeout_sec=120)
                    if not self.status():
                        print("Check status again or inspect the logs in README step 5.")
                else:
                    print("Reset cancelled.")
            else:
                print(HELP)


def reset_for_recording():
    """Restart the verified default Isaac stack, without reading terminal input."""
    robot = Robot()
    try:
        restart(robot.clock_active)
        print("Isaac clock running. Waiting for controllers and recording services.", flush=True)
        deadline = time.monotonic() + 180
        required = {"arm_controller", "gripper_controller", "joint_state_broadcaster"}
        while rclpy.ok() and time.monotonic() < deadline:
            if (robot.pick.wait_for_service(timeout_sec=2)
                    and robot.scene.wait_for_service(timeout_sec=2)
                    and required <= robot.active_controllers()
                    and robot.clock_active(3)):
                # collect.run checks the hand and regional service before randomizing.
                print("Isaac ready. Retrying the unsaved episode.", flush=True)
                return
            time.sleep(1)
        raise RuntimeError("Controllers or recording services did not become ready.")
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Automatic reset failed. Check Isaac before resuming. {exc}") from exc
    finally:
        robot.node.destroy_node()


if __name__ == "__main__":
    try:
        rclpy.init()
        try:
            Robot().prompt()
        finally:
            rclpy.try_shutdown()
    except EOFError:
        pass
    except KeyboardInterrupt:
        print("\nClient interrupted. Any submitted robot task may still be running.")
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
