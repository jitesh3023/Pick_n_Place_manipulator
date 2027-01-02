"""Record verified single-object transfers or full table clears in a new or existing local LeRobot dataset."""
import argparse
import json
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import random
import time

import numpy as np
import pyarrow.parquet as pq
import rclpy
from lerobot.configs.video import RGBEncoderConfig
from lerobot.datasets.lerobot_dataset import LeRobotDataset
from sensor_msgs.msg import Image, JointState

import collect
from randomize_object import OBJECTS, REGIONS

TARGETS = (*OBJECTS, "empty_table")
CLEAR_INSTRUCTIONS = (
    "Empty the table.",
    "Clear the table.",
    "Put everything on the table into the green bin.",
    "Move all five objects into the green bin.",
    "Pick up every object and put it in the bin.",
    "Clear the tabletop into the green container.",
    "Place all the objects in the bin.",
    "Please clear everything off the table.",
    "Put all five items in the green container.",
    "Transfer everything from the table to the bin.",
)
FPS = 10
MAX_FAILURES = 3
INSTRUCTIONS = (
    "Pick the red cube and place it in the green bin.",
    "Lift the red cube and drop it in the bin.",
    "Move the red cube into the green bin.",
    "Put the red cube in the bin.",
    "Pick up the red cube and put it in the green bin.",
    "Drop the red cube into the green bin.",
    "Grab the red cube and put it in the bin.",
    "Take the red cube off the table and put it in the green bin.",
    "Place the red cube inside the green container.",
    "Transfer the red cube from the table to the green bin.",
    "Please put the red cube in the green bin.",
    "Pick up the red cube and drop it in the bin, please.",
    "Please move the red block into the green bin.",
    "Put the red cube inside the container, please.",
    "Please grab the red cube and place it in the green bin.",
    "Take the red cube and put it in the bin for me.",
    "Please pick up the red block and put it in the green container.",
    "Move the red cube from the tabletop into the bin, please.",
    "Please lift the red cube and place it inside the bin.",
    "Put the red block in the green bin for me, please.",
    "Can you put the red cube in the green bin?",
    "Could you move the red cube into the bin?",
    "Would you please put the red block in the green container?",
    "Can you pick up the red cube and drop it in the green bin?",
    "Could you grab the red cube and put it in the bin for me?",
    "Would you mind putting the red cube in the green bin?",
    "Can you get the red cube off the table and into the bin?",
    "Could you please place the red cube inside the green container?",
    "Can you move the red block from the table into the green bin?",
    "Would you pick up the red cube and place it in the bin?",
    "I want the red cube in the green bin.",
    "I'd like you to put the red cube in the bin.",
    "The red cube goes in the green bin.",
    "Let's put the red cube in the green container.",
    "I need the red block moved into the green bin.",
    "The red cube belongs in the bin. Put it there, please.",
    "Get the red cube into the green bin.",
    "Red cube into the green bin, please.",
    "The red block on the table goes in the green bin.",
    "Let's move the red cube from the table into the bin.",
    "Put the cube that's red into the green bin.",
    "Of the cubes on the table, put the red one in the bin.",
    "Pick up the cube that's red and place it in the green container.",
    "Take the red block and drop it into the green bin.",
    "Grab the red cube, lift it up and put it in the bin.",
    "Carry the red cube over to the green bin and drop it in.",
    "Pick the red cube up off the table and put it inside the bin.",
    "Can you put the red cube from the table into the green container?",
    "Lift the red block off the table and place it in the green bin.",
    "Could you get the red cube into the green bin for me?",
)
JOINTS = ["shoulder_pan_joint", "shoulder_lift_joint", "elbow_joint",
          "wrist_1_joint", "wrist_2_joint", "wrist_3_joint", "robotiq_85_left_knuckle_joint"]
CAMERAS = {"observation.images.overhead": "/camera/rgb",
           "observation.images.wrist": "/wrist_camera/rgb"}
JOINT_TOPICS = {"observation.state": "/joint_states", "action": "/isaac_joint_commands"}


def resume_state(root, target):
    """Read a finalized local dataset before opening any writers or moving the arm."""
    info_path = root / "meta/info.json"
    if not info_path.is_file():
        raise SystemExit(f"No dataset metadata at {info_path}")
    info = json.loads(info_path.read_text())
    features = info["features"]
    if (info["robot_type"] != "ur5e_robotiq" or info["fps"] != FPS
            or any(features.get(k, {}).get("names") != JOINTS for k in JOINT_TOPICS)
            or any(features.get(k, {}).get("shape") != [480, 640, 3] for k in CAMERAS)):
        raise SystemExit("Dataset robot, frame rate or features do not match this recorder.")
    saved = info["total_episodes"]
    if not saved:
        raise SystemExit("No completed episodes in this dataset. Start a new recording.")
    episodes = pq.read_table(root / "meta/episodes", columns=["episode_index", "tasks", "length"])
    episodes = episodes.sort_by("episode_index").to_pydict()
    if (episodes["episode_index"] != list(range(saved))
            or sum(episodes["length"]) != info["total_frames"]
            or pq.read_table(root / "data", columns=["index"]).num_rows != info["total_frames"]):
        raise SystemExit("Inconsistent episode or frame counts. Dataset left unchanged.")
    for key in CAMERAS:
        if not any((root / "videos" / key).rglob("*.mp4")):
            raise SystemExit(f"Missing video stream for {key}.")
    instructions = instructions_for(target)
    remaining = []
    for labels in episodes["tasks"]:
        if not remaining:
            remaining = list(instructions)
        if len(labels) != 1 or labels[0] not in remaining:
            raise SystemExit("Unexpected or repeated instruction. Check the target and dataset.")
        remaining.remove(labels[0])
    random.shuffle(remaining)
    return saved, remaining


def create_dataset(root):
    features = {key: dict(dtype="float32", shape=(7,), names=JOINTS) for key in JOINT_TOPICS}
    for key in CAMERAS:
        features[key] = dict(dtype="video", shape=(480, 640, 3), names=["height", "width", "channels"])
    return LeRobotDataset.create(
        repo_id="local/" + root.name, root=root, robot_type="ur5e_robotiq",
        fps=FPS, features=features, rgb_encoder=RGBEncoderConfig(vcodec="h264"),
        image_writer_threads=4, metadata_buffer_size=1)


@contextmanager
def record(node, frames):
    # ROS spins during the MTC call. Keep one synchronized sample per 100 ms.
    cutoff = None

    def receive(key, msg):
        stamp = msg.header.stamp.sec + msg.header.stamp.nanosec * 1e-9
        index = round(stamp * FPS)
        if cutoff is not None and index > cutoff:
            return
        if abs(stamp - index / FPS) > .018:
            return
        frame = frames.setdefault(index, {})
        if key in frame and abs(frame[key][0] - index / FPS) <= abs(stamp - index / FPS):
            return
        if key in CAMERAS:
            if (msg.encoding, msg.height, msg.width, msg.step) != ("rgb8", 480, 640, 1920):
                raise SystemExit("Expected packed 640x480 RGB images.")
            value = np.frombuffer(msg.data, np.uint8).reshape(480, 640, 3)
        else:
            positions = dict(zip(msg.name, msg.position))
            value = np.array([positions[j] for j in JOINTS], dtype=np.float32)
            if not np.isfinite(value).all():
                raise SystemExit("Invalid joint data.")
        frame[key] = (stamp, value)

    subscriptions = []
    try:
        for key, topic in (CAMERAS | JOINT_TOPICS).items():
            kind = Image if key in CAMERAS else JointState
            subscriptions.append(node.create_subscription(
                kind, topic, lambda msg, key=key: receive(key, msg), 10))
        deadline = time.monotonic() + 10
        while not any(len(frame) == 4 for frame in frames.values()):
            if time.monotonic() >= deadline:
                raise SystemExit("Missing synchronized camera or joint data. No motion requested.")
            rclpy.spin_once(node, timeout_sec=.2)
        yield
        # A service reply can overtake queued camera callbacks. Keep a fixed
        # final sample index so newer joint messages cannot extend the recording.
        cutoff = max(frames)
        deadline = time.monotonic() + 1.
        while (time.monotonic() < deadline
               and any(len(frames.get(i, {})) < 4 for i in (cutoff - 1, cutoff))):
            rclpy.spin_once(node, timeout_sec=.05)
    finally:
        for sub in subscriptions:
            node.destroy_subscription(sub)


def demonstration(frames):
    # Exclude planning time. Keep a short lead-in and the return home.
    complete = sorted(i for i, frame in frames.items() if len(frame) == 4)
    if complete[-1] < max(frames) - 1:
        raise collect.AttemptFailed("Recording stopped before the transfer ended.")
    initial = frames[complete[0]]["action"][1]
    start = next((i for i in complete if np.max(abs(frames[i]["action"][1] - initial)) > .005), None)
    if start is None:
        raise collect.AttemptFailed("No commanded motion recorded.")
    samples = []
    for i in range(max(complete[0], start - 3), complete[-1] + 1):
        frame = frames.get(i, {})
        if len(frame) != 4:
            raise collect.AttemptFailed("Incomplete synchronized recording.")
        samples.append({key: value for key, (_, value) in frame.items()})
    return samples


def instructions_for(target):
    if target == "empty_table":
        return CLEAR_INSTRUCTIONS
    if target == "red_cube":
        return INSTRUCTIONS
    color, shape = target.split("_")
    phrases = []
    for text in INSTRUCTIONS:
        text = text.replace("Of the cubes", "Of the objects")
        text = text.replace("red block", "red cube").replace("cube", shape)
        phrases.append(text.replace("red", color).replace("Red", color.capitalize()))
    return phrases


def record_episodes(count, dataset, target="red_cube", *, saved=0, remaining=None, max_failures=MAX_FAILURES,
                    auto_reset=False):
    failures = attempts = resets = 0
    remaining = list(remaining or [])
    regions = []
    while saved < count:
        attempts += 1
        if not regions:
            regions = [name for name, quota in REGIONS.items() for _ in range(quota)]
            # Approximate only the unfinished cycle. Episode 1 used an interior slot.
            cycle = len(regions)
            if saved % cycle:
                if saved < cycle:
                    regions.remove("interior")
                regions = random.sample(regions, cycle - saved % cycle)
        # Retry the original scene until saved. It uses one interior slot.
        region = "original" if saved == 0 else random.choice(regions)
        print(f"Episode {saved + 1}/{count}, attempt {attempts}, region {region}", flush=True)
        frames = {}
        node = rclpy.create_node("recorder")
        try:
            try:
                collect.run(node, record(node, frames), region=region, target=target)
                samples = demonstration(frames)
            finally:
                node.destroy_node()
        except (collect.AttemptFailed, collect.ResetRequired) as exc:
            reset = isinstance(exc, collect.ResetRequired)
            if reset and (not auto_reset or target != "empty_table" or not rclpy.ok()):
                raise
            failures += 1
            print(f"Discarded ({failures}/{max_failures} consecutive): {exc}", flush=True)
            if failures >= max_failures:
                raise SystemExit(f"Stopped after {failures} consecutive failures. Saved {saved}/{count}.")
            if reset:
                if resets >= 2:
                    raise SystemExit(f"Two resets without a saved episode. Check Isaac. Saved {saved}/{count}.")
                resets += 1
                frames.clear()
                print(f"Resetting Isaac ({resets}/2 since last save). Saved {saved}/{count}.", flush=True)
                from cloud.task_cli import reset_for_recording
                reset_for_recording()
            continue
        # Use every phrasing once per shuffled cycle of verified episodes.
        if not remaining:
            remaining = list(instructions_for(target))
            random.shuffle(remaining)
        instruction = remaining.pop()
        print(f"Saving {len(samples)} frames: {instruction}", flush=True)
        for sample in samples:
            dataset.add_frame(dict(sample, task=instruction))
        dataset.save_episode()
        regions.remove("interior" if region == "original" else region)
        saved += 1
        failures = resets = 0
        print(f"Saved {saved}/{count} ({len(samples)} frames).", flush=True)
        del samples, sample
    print(f"Completed {saved} episodes. Attempts this session: {attempts}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", choices=TARGETS)
    parser.add_argument("--resume", type=Path, metavar="DATASET", help="Append to a local recording")
    parser.add_argument("--max-failures", type=int, default=MAX_FAILURES,
                        help="Stop after this many consecutive retryable discards (default: 3)")
    parser.add_argument("--auto-reset", action="store_true",
                        help="Restart the managed Isaac scene after interrupted table clears")
    args = parser.parse_args()
    if args.max_failures < 1:
        parser.error("--max-failures must be positive")
    saved, remaining = 0, []
    if args.resume:
        root = args.resume.resolve()
        target = next((name for name in TARGETS if root.name.startswith(f"ur5e_{name}_")), None)
        if not target or (args.target and args.target != target):
            parser.error("Dataset folder must match the recorded object.")
        saved, remaining = resume_state(root, target)
        print(f"Resuming {target} at {root}. Already saved: {saved}.")
        if saved % sum(REGIONS.values()):
            print("Previous regions unavailable. Remaining region quotas are approximate.")
        prompt = "Desired total successful episodes (including saved episodes)? "
    else:
        target = args.target or "red_cube"
        if target == "empty_table":
            print("Recording all five transfers as one episode per table clear.")
        else:
            print(f"Recording {target} transfers into the green bin.")
        prompt = "How many successful episodes? "
    if args.auto_reset:
        if target != "empty_table":
            parser.error("--auto-reset requires empty_table")
        print("Automatic reset enabled. Interrupted clears may restart the sim tmux windows.")
    answer = input(prompt).strip()
    if not answer.isdecimal() or int(answer) < 1:
        raise SystemExit("Enter a positive whole number.")
    count = int(answer)
    if count <= saved:
        print(f"Already saved {saved}. No changes made.")
        return
    if not args.resume:
        root = Path("/workspace/recordings") / datetime.now().strftime(f"ur5e_{target}_%Y%m%d_%H%M%S")
    print(f"Dataset: {root}", flush=True)
    rclpy.init()
    try:
        if args.resume:
            dataset = LeRobotDataset.resume(
                repo_id="local/" + root.name, root=root,
                rgb_encoder=RGBEncoderConfig(vcodec="h264"), image_writer_threads=4)
        else:
            dataset = create_dataset(root)
        try:
            if dataset.meta.total_episodes != saved:
                raise SystemExit("Episode count changed. Check for another recorder.")
            record_episodes(count, dataset, target, saved=saved, remaining=remaining,
                            max_failures=args.max_failures, auto_reset=args.auto_reset)
        finally:
            dataset.finalize()
    finally:
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
