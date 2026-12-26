"""Offline USD checks. Run with the Isaac Sim Python interpreter."""
import json
import math
from pathlib import Path
import unittest

from pxr import Gf, Usd, UsdGeom
from wrist_camera import CAMERA, CONFIG, GRAPH, SOURCE, TOOL, add_wrist_camera


class WristCameraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scene = Path(__file__).resolve().parents[1] / "classical/isaac/ur5e_robotiq_isaac/ur5e_robotiq_scene.usd"
        cls.stage = Usd.Stage.Open(str(scene))
        cls.before = cls.stage.GetRootLayer().ExportToString()
        add_wrist_camera(cls.stage)

    def test_independent_render_graphs(self):
        self.assertEqual(self.before, self.stage.GetRootLayer().ExportToString())
        for graph, camera, namespace, frame in (
                (SOURCE, "/World/scene_camera", "camera", "scene_camera_optical"),
                (GRAPH, CAMERA, "wrist_camera", "wrist_camera_optical")):
            product = self.stage.GetPrimAtPath(graph + "/RenderProduct")
            self.assertEqual([str(p) for p in product.GetRelationship("inputs:cameraPrim").GetTargets()], [camera])
            for name in ("RGBPublish", "DepthPublish", "DepthPclPublish", "CameraInfoPublish"):
                node = self.stage.GetPrimAtPath(graph + "/" + name)
                self.assertEqual(node.GetAttribute("inputs:nodeNamespace").Get(), namespace)
                self.assertEqual(node.GetAttribute("inputs:frameId").Get(), frame)
                self.assertEqual(str(node.GetAttribute("inputs:renderProductPath").GetConnections()[0]),
                                 graph + "/RenderProduct.outputs:renderProductPath")

    def test_mount_and_visible_workspace(self):
        mount = json.loads(CONFIG.read_text())
        camera = UsdGeom.Camera.Get(self.stage, CAMERA)
        self.assertEqual(str(camera.GetPrim().GetParent().GetPath()), TOOL)
        transform = camera.GetLocalTransformation()
        self.assertTrue(Gf.IsClose(transform.ExtractTranslation(), Gf.Vec3d(*mount["xyz_m"]), 1e-7))
        roll = mount["roll_rad"]
        forward = Gf.Vec3d(0, -math.sin(roll), math.cos(roll))
        self.assertTrue(Gf.IsClose(transform.TransformDir(Gf.Vec3d(0, 0, -1)), forward, 1e-7))
        for x in (-.043, 0., .043):
            for z in (.15, .21):
                point = transform.GetInverse().Transform(Gf.Vec3d(x, 0, z))
                self.assertLess(point[2], -.01)
                for i, aperture in enumerate((20., 15.)):
                    self.assertLess(abs(point[i]/point[2]), aperture/22.)


if __name__ == "__main__":
    unittest.main()
