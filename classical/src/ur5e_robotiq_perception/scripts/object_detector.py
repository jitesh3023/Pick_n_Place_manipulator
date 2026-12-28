#!/usr/bin/env python3
"""Text query -> VLM box in the RGB image -> 3D box from depth -> MoveIt collision object.

Service: /detect_object (ur5e_robotiq_perception/srv/DetectObject)
    ros2 service call /detect_object ur5e_robotiq_perception/srv/DetectObject "{query: 'red cube'}"

Assumes objects rest on a horizontal surface at height `support_z` in `target_frame`,
seen from above (Module 5 top-down camera). Only the visible top face is measured,
so the box is extended down to the surface.
"""
import math
import re
import threading
import time

import cv2
import numpy as np
import rclpy
import torch
from cv_bridge import CvBridge
from geometry_msgs.msg import Pose, PoseStamped, Vector3
from moveit_msgs.msg import CollisionObject, PlanningScene
from moveit_msgs.srv import ApplyPlanningScene
from PIL import Image as PILImage
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.time import Time
from sensor_msgs.msg import CameraInfo, Image, PointCloud2
from sensor_msgs_py import point_cloud2
from shape_msgs.msg import SolidPrimitive
from tf2_ros import Buffer, TransformListener
from transformers import AutoProcessor, Florence2ForConditionalGeneration

from ur5e_robotiq_perception.srv import DetectObject

TASK = "<OPEN_VOCABULARY_DETECTION>"

# OpenCV HSV ranges (H 0-179). Each colour is a list of (lower, upper) bounds.
COLOURS = {
    "red":    [((0, 100, 60), (10, 255, 255)), ((170, 100, 60), (179, 255, 255))],
    "orange": [((11, 100, 60), (22, 255, 255))],
    "yellow": [((23, 100, 60), (34, 255, 255))],
    "green":  [((35, 80, 40), (85, 255, 255))],
    "cyan":   [((86, 80, 40), (95, 255, 255))],
    "blue":   [((96, 80, 40), (130, 255, 255))],
    "purple": [((131, 60, 40), (160, 255, 255))],
    "pink":   [((161, 60, 60), (169, 255, 255))],
    "white":  [((0, 0, 200), (179, 40, 255))],
    "black":  [((0, 0, 0), (179, 255, 50))],
    "grey":   [((0, 0, 60), (179, 40, 199))],
}
COLOURS["gray"] = COLOURS["grey"]


def quat_to_matrix(q):
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def best_colour_box(boxes, colour_mask, minimum, min_pixels=1):
    """Prefer the strongest colour coverage, retaining detector order on ties."""
    h, w = colour_mask.shape
    best = None
    for x0, y0, x1, y1 in boxes:
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if x1 <= x0 or y1 <= y0:
            continue
        region = colour_mask[y0:y1, x0:x1]
        if np.count_nonzero(region) < min_pixels:
            continue
        fraction = region.mean()
        if fraction >= minimum and (best is None or fraction > minimum):
            best = [x0, y0, x1, y1]
            minimum = fraction
    return best


class ObjectDetector(Node):
    def __init__(self):
        super().__init__("object_detector")
        p = self.declare_parameter
        self.model_id = p("model_id", "florence-community/Florence-2-base").value
        torch.set_num_threads(p("num_threads", 8).value)
        rgb_topic = p("rgb_topic", "/camera/rgb").value
        depth_topic = p("depth_topic", "/camera/depth").value
        info_topic = p("camera_info_topic", "/camera/camera_info").value
        self.target_frame = p("target_frame", "world").value
        self.support_z = p("support_z", 0.0).value
        self.min_height = p("min_height", 0.01).value
        self.min_points = p("min_points", 50).value
        self.min_colour_fraction = p("min_colour_fraction", 0.2).value

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.get_logger().info(f"Loading {self.model_id} on {self.device} ...")
        t = time.time()
        self.processor = AutoProcessor.from_pretrained(self.model_id)
        self.dino = self.model_id.startswith("IDEA-Research/grounding-dino-")
        if self.dino:
            from transformers import AutoModelForZeroShotObjectDetection
            torch.set_float32_matmul_precision("high")
            self.model = AutoModelForZeroShotObjectDetection.from_pretrained(
                self.model_id).to(self.device).eval()
        else:
            self.model = Florence2ForConditionalGeneration.from_pretrained(
                self.model_id, torch_dtype=torch.float32).to(self.device).eval()
        self.get_logger().info(f"Model loaded in {time.time() - t:.1f} s")

        self.use_sam = p("use_sam", False).value
        if self.use_sam:
            from transformers import Sam2Model, Sam2Processor
            checkpoint = "facebook/sam2.1-hiera-small"
            revision = "ee5bba1d82bb8749febdf90f45e84b687142ba03"
            self.get_logger().info(f"Loading {checkpoint} on {self.device}")
            self.sam_processor = Sam2Processor.from_pretrained(checkpoint, revision=revision)
            self.sam = Sam2Model.from_pretrained(
                checkpoint, revision=revision, use_kernels=False).to(self.device).eval()
        self.mask_pub = self.create_publisher(Image, "~/mask", 1)
        self.box_pub = self.create_publisher(CollisionObject, "~/grasp_box", 8)
        self.cloud_pub = self.create_publisher(PointCloud2, "~/object_cloud", 1)
        self.bridge = CvBridge()
        self.rgb = self.depth = self.info = None
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

        # Inference uses one snapshot. Yield to the executor for the MoveIt reply
        # so high-rate camera callbacks do not compete with inference for the GIL.
        io_group = ReentrantCallbackGroup()
        self.create_subscription(Image, rgb_topic, self._on_rgb, 1, callback_group=io_group)
        self.create_subscription(Image, depth_topic, self._on_depth, 1, callback_group=io_group)
        self.create_subscription(CameraInfo, info_topic, self._on_info, 1, callback_group=io_group)
        self.scene_client = self.create_client(ApplyPlanningScene, "/apply_planning_scene",
                                               callback_group=io_group)
        self.debug_pub = self.create_publisher(Image, "~/debug_image", 1)
        self.create_service(DetectObject, "/detect_object", self._on_detect,
                            callback_group=MutuallyExclusiveCallbackGroup())
        self.get_logger().info("Ready: /detect_object")

    def _on_rgb(self, msg):
        self.rgb = msg

    def _on_depth(self, msg):
        self.depth = msg

    def _on_info(self, msg):
        self.info = msg

    def _ground(self, rgb, query):
        image = PILImage.fromarray(rgb)
        if self.dino:
            inputs = self.processor(images=image, text=query.rstrip(".") + ".",
                                    size={"shortest_edge": 480, "longest_edge": 640},
                                    return_tensors="pt").to(self.device)
            with torch.inference_mode():
                output = self.model(**inputs)
                scores = output.logits[0].sigmoid().amax(-1)
                idx = scores.argsort(descending=True)[:10]
                boxes = output.pred_boxes[0, idx[scores[idx] >= 0.30]]
                center, half = boxes[:, :2], boxes[:, 2:] / 2
                corners = torch.cat((center - half, center + half), dim=1)
                return (corners * corners.new_tensor(image.size * 2)).round().long().tolist()
        inputs = self.processor(text=TASK + query, images=image, return_tensors="pt").to(self.device)
        with torch.inference_mode():
            ids = self.model.generate(input_ids=inputs["input_ids"], pixel_values=inputs["pixel_values"],
                                      max_new_tokens=128, num_beams=1, do_sample=False)
        text = self.processor.batch_decode(ids, skip_special_tokens=False)[0]
        result = self.processor.post_process_generation(text, task=TASK, image_size=image.size)[TASK]
        return [[int(round(v)) for v in b] for b in result["bboxes"]]

    @torch.inference_mode()
    def _segment(self, rgb, bbox):
        inputs = self.sam_processor(images=PILImage.fromarray(rgb),
                                    input_boxes=[[list(map(int, bbox))]], return_tensors="pt")
        inputs = inputs.to(self.device)
        output = self.sam(**inputs, multimask_output=False)
        masks = self.sam_processor.post_process_masks(
            output.pred_masks.cpu(), inputs["original_sizes"].cpu())
        mask = masks[0][0, 0].numpy().astype(bool)
        if mask.shape != rgb.shape[:2]:
            raise ValueError("SAM mask does not match camera resolution")
        return mask

    async def _on_detect(self, req, res):
        query = req.query.strip().lower()
        inventory = query.startswith("inventory:")
        if inventory:
            if not req.dry_run:
                res.message = "Inventory requires dry_run."
                return res
            query = query.removeprefix("inventory:").strip()
        in_bin = query.endswith(" from the green bin")
        if in_bin:
            query = query.removesuffix(" from the green bin")
        # All clients must use the same MoveIt ID for this one scene object.
        # Otherwise the second box blocks gripper closure on the first.
        if re.fullmatch(r"(?:the )?(?:pink|purple|magenta)[ _-]+(?:block|cuboid)", query):
            query = "purple block"
        if not query:
            res.message = "empty query"
            return res
        if self.rgb is None or self.depth is None or self.info is None:
            res.message = "no RGB/depth/camera_info received yet (is Isaac playing?)"
            return res
        rgb_msg, depth_msg, info = self.rgb, self.depth, self.info
        rgb = self.bridge.imgmsg_to_cv2(rgb_msg, "rgb8")
        depth = self.bridge.imgmsg_to_cv2(depth_msg).astype(np.float32)
        if depth_msg.encoding == "16UC1":
            depth /= 1000.0
        if depth.shape[:2] != rgb.shape[:2]:
            res.message = f"RGB {rgb.shape[:2]} and depth {depth.shape[:2]} sizes differ"
            return res

        t = time.time()
        try:
            boxes = self._ground(rgb, query)
        except (ValueError, RuntimeError) as e:
            res.message = f"{self.model_id} inference failed: {e}"
            return res
        self.get_logger().info(f"'{query}': {len(boxes)} box(es) in {time.time() - t:.3f} s: {boxes}")
        compact_prompt = self.use_sam and query in ("blue cube", "yellow cylinder")
        if not boxes and not compact_prompt:
            res.message = f"{self.model_id} found nothing for '{query}'"
            return res
        # A higher scoring box can include a differently coloured support.
        # Compare coverage across proposals before selecting the SAM prompt.
        h, w = depth.shape
        colour_words = [c for c in re.findall(r"[a-z]+", query) if c in COLOURS]
        colour_mask = np.ones((h, w), bool)
        if colour_words:
            hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
            colour_mask.fill(False)
            for lo, hi in COLOURS[colour_words[0]]:
                colour_mask |= cv2.inRange(hsv, np.array(lo), np.array(hi)) > 0
        if compact_prompt:
            # The detector can miss small objects next to the bin.
            # Only use a unique compact component as an additional SAM prompt.
            _, _, stats, _ = cv2.connectedComponentsWithStats(colour_mask.astype(np.uint8))
            regions = [(int(x), int(y), int(x + width), int(y + height))
                       for x, y, width, height, area in stats[1:]
                       if area >= self.min_points and area >= .6 * width * height
                       and .65 <= width / height <= 1.55]
            if len(regions) == 1:
                boxes = [*boxes, regions[0]]
        best = best_colour_box(boxes, colour_mask, self.min_colour_fraction, self.min_points)
        if best is None:
            if boxes:
                self._publish_debug(rgb, boxes[0], query, ok=False)
            res.message = f"No valid box for '{query}' passed colour and bounds checks"
            return res

        res.bbox = best
        x0, y0, x1, y1 = best
        mask = np.zeros((h, w), bool)
        mask[y0:y1, x0:x1] = colour_mask[y0:y1, x0:x1]
        if self.use_sam:
            try:
                segment = self._segment(rgb, res.bbox)
            except (ValueError, RuntimeError) as exc:
                res.message = f"SAM failed: {exc}"
                return res
            # Reject masks that select the support or an unrelated object.
            overlap = np.count_nonzero(segment & mask)
            if overlap < self.min_points or overlap < self.min_colour_fraction * segment.sum():
                res.message = f"SAM mask for '{query}' failed overlap checks. Scene unchanged."
                return res
            mask = segment

        points, err = self._points_in_target(depth, mask, info, depth_msg.header.frame_id)
        if err:
            res.message = err
            return res
        if inventory and len(points):
            # Select the support before fitting the object, including spheres.
            x, y = np.median(points[:, :2], axis=0)
            in_bin = abs(x - .55) < .16 and abs(y - .37) < .11
        if in_bin:
            if self.target_frame != "world":
                res.message = "Bin retrieval requires world coordinates."
                return res
            # Inventory needs the full footprint to flag objects across the rim.
            if not inventory:
                points = points[(abs(points[:, 0] - .55) < .159) & (abs(points[:, 1] - .37) < .109)]
        support = .010 if in_bin else self.support_z
        points = points[points[:, 2] > support + self.min_height]
        if len(points) < self.min_points:
            self._publish_debug(rgb, res.bbox, query, ok=False)
            res.message = (f"only {len(points)} 3D points above the surface inside box {res.bbox} "
                           f"(need {self.min_points})")
            return res

        try:
            if in_bin and (points[:, 2].max() > .14 or max(np.ptp(points[:, :2], axis=0)) > .15):
                raise ValueError("Expected one small object inside the bin.")
            pose, size = self._validated_box(query, points, support)
            # SAM may include depth from the arm along a cube edge. Only
            # publish samples inside the validated oriented cube (+3 mm).
            if re.sub(r"[^a-z0-9]+", "_", query).strip("_") in ("red_cube", "blue_cube"):
                pos, q = pose.position, pose.orientation
                yaw = 2 * math.atan2(q.z, q.w)
                c, s = math.cos(yaw), math.sin(yaw)
                dx, dy, dz = (points - [pos.x, pos.y, pos.z]).T
                keep = ((abs(c*dx + s*dy) <= size.x/2 + .003)
                        & (abs(c*dy - s*dx) <= size.y/2 + .003)
                        & (abs(dz) <= size.z/2 + .003))
                points = points[keep]
                if len(points) < self.min_points:
                    raise ValueError("Too few depth samples inside the validated cube.")
        except ValueError as exc:
            self._publish_debug(rgb, res.bbox, query, ok=False)
            res.message = str(exc)
            return res
        res.pose = PoseStamped()
        res.pose.header.frame_id = self.target_frame
        res.pose.header.stamp = depth_msg.header.stamp
        res.pose.pose = pose
        res.size = size
        res.object_id = re.sub(r"[^a-z0-9]+", "_", query).strip("_")
        if inventory:
            # Publishing the object cloud would trigger GraspGenX.
            res.success = True
            res.message = "inventory"
            return res
        mask_msg = self.bridge.cv2_to_imgmsg(mask.astype(np.uint8) * 255, "mono8")
        mask_msg.header = rgb_msg.header
        self.mask_pub.publish(mask_msg)
        # Publish the bounding geometry for private collision screening only.
        self.box_pub.publish(self._collision_box(res.object_id, res.pose, size))
        self.cloud_pub.publish(point_cloud2.create_cloud_xyz32(
            res.pose.header, points.astype(np.float32)))
        self._publish_debug(rgb, res.bbox, query, ok=True, mask=mask)

        summary = (f"'{query}' at ({pose.position.x:.3f}, {pose.position.y:.3f}, {pose.position.z:.3f}) "
                   f"size ({size.x:.3f}, {size.y:.3f}, {size.z:.3f}) m")
        if req.dry_run:
            res.success, res.message = True, summary + " (dry run)"
            return res
        ok, err = await self._add_to_scene(res.object_id, res.pose, size)
        res.success = ok
        res.message = summary + (f", added to planning scene as '{res.object_id}'" if ok else f", but {err}")
        self.get_logger().info(res.message)
        return res

    def _points_in_target(self, depth, mask, info, camera_frame):
        v, u = np.nonzero(mask)
        z = depth[v, u]
        valid = np.isfinite(z) & (z > 0)
        u, v, z = u[valid], v[valid], z[valid]
        fx, fy, cx, cy = info.k[0], info.k[4], info.k[2], info.k[5]
        cam = np.stack([(u - cx) * z / fx, (v - cy) * z / fy, z], axis=1)
        frame = camera_frame or info.header.frame_id
        try:
            tf = self.tf_buffer.lookup_transform(self.target_frame, frame, Time())
        except Exception as e:  # noqa: BLE001 - report any TF failure to the caller
            return None, f"no TF {self.target_frame} <- {frame}: {e}"
        r = quat_to_matrix(tf.transform.rotation)
        tr = tf.transform.translation
        return cam @ r.T + np.array([tr.x, tr.y, tr.z]), None

    def _validated_box(self, query, points, support):
        if query in ("orange sphere", "orange ball"):
            # A bounding box on the visible cap is biased toward the camera.
            # Fit the center using the curved depth surface instead.
            design = np.column_stack((2 * points, np.ones(len(points))))
            fit, _, rank, _ = np.linalg.lstsq(design, (points ** 2).sum(axis=1), rcond=None)
            center = fit[:3]
            radii = np.linalg.norm(points - center, axis=1)
            if (rank != 4 or abs(center[2] - support - .0305) > .003
                    or np.mean(abs(radii - .0305) < .0025) < .90):
                raise ValueError("Unreliable tabletop ball depth. Scene unchanged.")
            pose = Pose()
            pose.position.x, pose.position.y, pose.position.z = center.tolist()
            return pose, Vector3(x=.061, y=.061, z=.061)
        if query == "yellow cylinder":
            pose, size = self._fit_box(points, support)
            if not (.040 <= size.x <= .065 and .040 <= size.y <= .065 and .070 <= size.z <= .090):
                raise ValueError("Depth does not match the upright yellow cylinder. Scene unchanged.")
            return pose, size
        # Both scene cubes have a 50 mm face.
        # Depth at the gripper edge can be much closer than the red surface.
        if re.sub(r"[^a-z0-9]+", "_", query).strip("_") not in ("red_cube", "blue_cube"):
            return self._fit_box(points, support)
        top = float(np.median(points[:, 2]))
        face = points[np.abs(points[:, 2] - top) <= .003]
        if (min(abs(top - support - h) for h in (.05, .07)) > .003
                or len(face) < max(self.min_points, .6 * len(points))):
            raise ValueError("Unreliable cube depth. Scene unchanged. Move the gripper clear and retry.")
        pose, size = self._fit_box(face, support)
        if not all(.040 <= side <= .055 for side in (size.x, size.y)):
            raise ValueError("Incomplete cube face. Scene unchanged. Move the gripper clear and retry.")
        pose.position.z = top - .025
        size.x = size.y = size.z = .050
        return pose, size

    def _fit_box(self, points, support):
        xy = points[:, :2]
        lo, hi = np.percentile(xy, 1, axis=0), np.percentile(xy, 99, axis=0)
        xy = xy[np.all((xy >= lo) & (xy <= hi), axis=1)].astype(np.float32)
        (cx, cy), (sx, sy), angle = cv2.minAreaRect(xy)
        top = float(np.percentile(points[:, 2], 98))
        yaw = math.radians(angle)
        pose = Pose()
        pose.position.x, pose.position.y = float(cx), float(cy)
        pose.position.z = (top + support) / 2.0
        pose.orientation.z, pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        return pose, Vector3(x=float(sx), y=float(sy), z=top - support)

    @staticmethod
    def _collision_box(object_id, pose, size):
        obj = CollisionObject()
        obj.header = pose.header
        obj.id = object_id
        obj.type.db = "ur5e_detector"
        obj.type.key = object_id
        obj.pose = pose.pose
        box = SolidPrimitive(type=SolidPrimitive.BOX, dimensions=[size.x, size.y, size.z])
        obj.primitives.append(box)
        obj.primitive_poses.append(Pose())  # relative to obj.pose
        obj.operation = CollisionObject.ADD  # ADD with an existing id replaces it
        return obj

    async def _add_to_scene(self, object_id, pose, size):
        if not self.scene_client.wait_for_service(timeout_sec=2.0):
            return False, "/apply_planning_scene is not available (is move_group running?)"
        obj = self._collision_box(object_id, pose, size)
        scene = PlanningScene(is_diff=True)
        scene.robot_state.is_diff = True
        scene.world.collision_objects.append(obj)

        future = self.scene_client.call_async(ApplyPlanningScene.Request(scene=scene))
        timer = threading.Timer(5.0, future.cancel)
        timer.start()
        try:
            result = await future
        finally:
            timer.cancel()
        if result is None:
            return False, "/apply_planning_scene timed out"
        if not result.success:
            return False, "move_group rejected the planning scene update"
        return True, ""

    def _publish_debug(self, rgb, bbox, label, ok, mask=None):
        img = rgb.copy()
        if mask is not None:
            contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL,
                                            cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(img, contours, -1, (0, 255, 255), 1)
        colour = (0, 255, 0) if ok else (255, 0, 0)
        cv2.rectangle(img, (bbox[0], bbox[1]), (bbox[2], bbox[3]), colour, 2)
        cv2.putText(img, label, (bbox[0], max(15, bbox[1] - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colour, 2)
        msg = self.bridge.cv2_to_imgmsg(img, "rgb8")
        msg.header.frame_id = self.rgb.header.frame_id
        self.debug_pub.publish(msg)


def main():
    rclpy.init()
    node = ObjectDetector()
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
