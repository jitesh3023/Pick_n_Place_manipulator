"""Add a wrist RGB-D stream to the Isaac stage's unsaved session layer."""
import json
import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom


TOOL = "/World/ur5e_robotiq/wrist_3_link/flange/tool0"
CAMERA = TOOL + "/wrist_camera"
SOURCE = "/Graph/ROS_Camera"
GRAPH = "/Graph/ROS_WristCamera"
CONFIG = Path(__file__).resolve().parents[1] / "classical/src/ur5e_robotiq_bringup/config/wrist_camera.json"


def add_wrist_camera(stage):
    if not stage.GetPrimAtPath(TOOL) or not stage.GetRootLayer().GetPrimAtPath(SOURCE):
        raise ValueError("Expected the UR5e tool0 and overhead ROS camera graph")
    if stage.GetPrimAtPath(CAMERA) or stage.GetPrimAtPath(GRAPH):
        raise ValueError("Wrist camera paths already in use")
    mount = json.loads(CONFIG.read_text())
    layer = stage.GetSessionLayer()
    with Usd.EditContext(stage, layer):
        camera = UsdGeom.Camera.Define(stage, CAMERA)
        camera.AddTranslateOp().Set(Gf.Vec3d(*mount["xyz_m"]))
        # USD looks down -Z with +Y up. ROS optical uses +Z forward, +Y down.
        camera.AddRotateXOp(UsdGeom.XformOp.PrecisionDouble).Set(math.degrees(mount["roll_rad"]) - 180.)
        camera.CreateFocalLengthAttr(11.)
        camera.CreateHorizontalApertureAttr(20.)
        camera.CreateVerticalApertureAttr(15.)
        camera.CreateClippingRangeAttr(Gf.Vec2f(.01, 3.))
        Sdf.CreatePrimInLayer(layer, "/Graph")
        # Copy and retarget before exposing the graph to the running bridge.
        with Sdf.ChangeBlock():
            if not Sdf.CopySpec(stage.GetRootLayer(), SOURCE, layer, GRAPH):
                raise RuntimeError("Cannot copy overhead camera graph")
            render = layer.GetPrimAtPath(GRAPH + "/RenderProduct")
            render.relationships["inputs:cameraPrim"].targetPathList.explicitItems = [Sdf.Path(CAMERA)]
            for name in ("CameraInfoPublish", "RGBPublish", "DepthPublish", "DepthPclPublish"):
                attrs = layer.GetPrimAtPath(GRAPH + "/" + name).attributes
                attrs["inputs:nodeNamespace"].default = "wrist_camera"
                attrs["inputs:frameId"].default = mount["frame"]
