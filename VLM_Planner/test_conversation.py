import json
import unittest
from unittest.mock import patch
from conversation import Conversation, decode, resolve_request
from planner import turn


class ToolTests(unittest.TestCase):
    def test_graspgenx_cancel_and_occupied(self):
        prompt = "graspgenx pick the blue cube and place it on the table"
        for held, angle in [([], 0.), (["red_cube"], .45), ([], .7)]:
            with patch("planner.state", return_value=dict(moveit_attached=held, knuckle_rad=angle)), \
                    patch("builtins.input", return_value="n") as confirm, patch("conversation.call") as call:
                with self.assertRaises((RuntimeError, ValueError)):
                    turn(None, Conversation(), prompt, "execute", None, [])
                self.assertEqual(confirm.called, angle == 0.)
                call.assert_not_called()

    def test_graspgenx_request_mode(self):
        from types import SimpleNamespace
        service = SimpleNamespace(PickPlace=SimpleNamespace(Request=SimpleNamespace))
        prompt = "graspgenx pick the blue cube and place it on the green pad"
        for mode in ("preview", "execute"):
            with patch.dict("sys.modules", {"ur5e_robotiq_pick_place.srv": service}), \
                    patch("wrist_refinement.preview_wrist") as wrist, \
                    patch("planner.state", return_value=dict(moveit_attached=[], knuckle_rad=0.)), \
                    patch("builtins.input", return_value="y") as confirm, \
                    patch("conversation.call", return_value=SimpleNamespace(success=True, message="ok")) as call:
                turn(None, Conversation(), prompt, mode, None, [])
                self.assertEqual(confirm.call_count, int(mode == "execute"))
                self.assertEqual(wrist.call_count, int(mode == "preview"))
                call.assert_called_once()
                self.assertEqual(call.call_args.args[3].plan_only, mode == "preview")

    def test_repeat_location(self):
        reply = json.dumps({"tool": "say", "text": "blue cube at (0.310, 0.290, 0.025)"})
        self.assertEqual(resolve_request("Where is the blue cube?", reply),
                         [{"tool": "detect", "object": "blue cube"}])
        for prompt in ("where is it?", "where is the gripper?", "where is the cube now?"):
            self.assertEqual(resolve_request(prompt, reply), decode(reply))

    def test_reject_entire_batch(self):
        bad = [{"tool":"exec"}, {"tool":"gripper","position":"release"},
               {"tool":"home","execute":True},{"tool":"move","direction":"left","mm":True},
               {"tool":"move","direction":"right","mm":401}, {"tool":"hold","object":"x; y"},
               {"tool":"say","text":"maybe?"}]
        for step in bad:
            with self.assertRaises(ValueError):
                decode(json.dumps([{"tool":"home"},step]))

    def test_memory(self):
        chat = Conversation()
        chat.remember("find the cube","preview",[{"result":"red cube"}])
        request = json.loads(chat.request("hold it",{"moveit_attached":[]},"execute"))
        self.assertEqual(request["history"][0]["mode"],"preview")
        self.assertEqual(request["live_state"]["moveit_attached"],[])

    @patch("planner.frame")
    @patch("planner.state",return_value={"moveit_attached":[]})
    @patch("planner.invoke")
    def test_preview_pair(self,invoke,state,frame):
        steps = [{"tool":"hold","object":"red cube"},{"tool":"place","target":"green pad"}]
        turn(None,Conversation(),"transfer","preview",lambda *_: json.dumps(steps),[])
        invoke.assert_called_once_with(None,steps[0],False,steps[1])

    @patch("planner.frame")
    @patch("planner.state",return_value={"moveit_attached":[]})
    @patch("planner.invoke",side_effect=RuntimeError("tracking error"))
    def test_stop(self,invoke,state,frame):
        steps = [{"tool":"gripper","position":"open"},{"tool":"home"}]
        with patch("builtins.input",return_value="y"), self.assertRaises(RuntimeError):
            turn(None,Conversation(),"open and return","execute",lambda *_: json.dumps(steps),[])
        self.assertEqual(invoke.call_count,1)

    @patch("planner.state",return_value={"moveit_attached":[]})
    @patch("planner.invoke")
    def test_decline(self,invoke,state):
        with patch("builtins.input",return_value="n"), self.assertRaises(ValueError):
            turn(None,Conversation(),"go right 5 cm in camera view","execute",None,[])
        invoke.assert_not_called()

    @patch("planner.invoke",return_value="planned")
    def test_follow_up(self,invoke):
        chat = Conversation()
        for text in ("go right", "5 cm", "in camera view"):
            results = []
            turn(None,chat,text,"preview",None,results)
            chat.remember(text,"preview",results)
        invoke.assert_called_once_with(None,{"tool":"move","direction":"right","mm":50},False,None)

    @patch("planner.frame")
    @patch("planner.state",return_value={"moveit_attached":[]})
    @patch("planner.invoke")
    def test_reject_wrong_units(self,invoke,state,frame):
        bad = '[{"tool":"move","direction":"left","mm":5}]'
        with self.assertRaises(ValueError):
            turn(None,Conversation(),"slide left by 5 cm on screen","preview",lambda *_:bad,[])
        invoke.assert_not_called()

    @patch("planner.frame")
    @patch("planner.state",return_value={"moveit_attached":[]})
    @patch("planner.invoke",side_effect=[RuntimeError("no complete plan returned"), "planned"])
    def test_retry_only_preview(self,invoke,state,frame):
        results = []
        turn(None,Conversation(),"home","preview",lambda *_:'[{"tool":"home"}]',results)
        self.assertEqual(invoke.call_count,2)
        self.assertEqual(results[-1]["result"],"planned")

    @patch("planner.frame")
    @patch("planner.state",side_effect=[{"moveit_attached":[]},{"moveit_attached":[]},
                                       {"moveit_attached":["red_cube"],"knuckle_rad":.7}])
    @patch("planner.invoke",return_value="completed")
    def test_empty_grasp_stops(self,invoke,state,frame):
        steps = [{"tool":"hold","object":"red cube"},{"tool":"place","target":"green pad"}]
        with patch("builtins.input",return_value="y"), self.assertRaisesRegex(RuntimeError,"travel limit"):
            turn(None,Conversation(),"pick and place","execute",lambda *_:json.dumps(steps),[])
        self.assertEqual(invoke.call_count,1)

class PickupRequestTests(unittest.TestCase):
    request = "can you pick up the red cube from the green pad please?"
    detection = '[{"tool":"detect","object":"red cube"}]'

    @patch("planner.frame")
    @patch("planner.state", return_value={"moveit_attached":[]})
    @patch("planner.invoke")
    def test_detect_only_still_requires_confirmation(self, invoke, state, frame):
        with patch("builtins.input", return_value="n") as confirm, self.assertRaisesRegex(ValueError, "Cancelled"):
            turn(None, Conversation(), self.request, "execute", lambda *_: self.detection, [])
        confirm.assert_called_once()
        invoke.assert_not_called()

    def test_source_is_not_destination(self):
        from conversation import resolve_request
        self.assertEqual(resolve_request(self.request, self.detection),
                         [{"tool":"hold","object":"red cube"}])

    def test_no_unrequested_motion(self):
        from conversation import resolve_request
        for text in ("where is the red cube?", "don't pick up the red cube",
                     "pick up the blue cube", "pick up the red cube and place it on the green pad",
                     "can you see the red cube on the green pad?"):
            with self.subTest(text=text):
                self.assertEqual(resolve_request(text,self.detection),json.loads(self.detection))

class MultipleResponseTests(unittest.TestCase):
    hold = '{"tool":"hold","object":"red cube"}'
    place = '{"tool":"place","target":"green pad"}'

    def test_multiline_calls(self):
        expected = [json.loads(self.hold), json.loads(self.place)]
        for raw in (self.hold + "\n" + self.place,
                    "[" + self.hold + "]\r\n[" + self.place + "]",
                    json.dumps(expected, indent=2)):
            self.assertEqual(decode(raw), expected)

    @patch("planner.frame")
    @patch("planner.state", return_value={"moveit_attached":[]})
    @patch("planner.invoke")
    def test_invalid_tail_never_dispatches_first_step(self, invoke, state, frame):
        for suffix in ("trailing text", '{"tool":', '{"tool":"unknown"}',
                       '[]', '\n'.join([self.place]*6)):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                turn(None, Conversation(), "pick and place", "execute",
                     lambda *_: self.hold + "\n" + suffix, [])
        invoke.assert_not_called()


class PlacementRecoveryTests(unittest.TestCase):
    def test_state_read_retries_once(self):
        from conversation import state
        with patch("conversation._read_state", side_effect=[TimeoutError(), {"moveit_attached": ["blue_cube"]}]):
            self.assertEqual(state(None)["moveit_attached"], ["blue_cube"])
        with patch("conversation._read_state", side_effect=TimeoutError()) as read:
            with self.assertRaises(RuntimeError):
                state(None)
            self.assertEqual(read.call_count, 2)

    @patch("planner.invoke", return_value="planned")
    def test_place_only_without_history(self, invoke):
        turn(None, Conversation(), "place it in the green bin", "preview", None, [])
        invoke.assert_called_once_with(None, {"tool": "place", "target": "green bin"}, False, None)

    @patch("planner.state", return_value={"moveit_attached": ["blue_cube"]})
    @patch("builtins.input", return_value="n")
    @patch("planner.invoke")
    def test_place_requires_confirmation(self, invoke, confirm, state):
        with self.assertRaises(ValueError):
            turn(None, Conversation(), "drop the held item in the green bin", "execute", None, [])
        confirm.assert_called_once()
        invoke.assert_not_called()


class CornerTests(unittest.TestCase):
    def test_corner_route(self):
        from planner import bin_corner_steps
        prompt = "pick the yellow cylinder and place it at top left corner of the green bin"
        self.assertEqual(bin_corner_steps(prompt), [
            {"tool": "hold", "object": "yellow cylinder"},
            {"tool": "place", "target": "top left corner of the green bin"}])
        self.assertIsNone(bin_corner_steps("do not " + prompt))
        self.assertIsNone(bin_corner_steps(prompt + " and move left"))

    @patch("planner.state", return_value={"moveit_attached": []})
    @patch("builtins.input", return_value="n")
    @patch("planner.invoke")
    def test_corner_cancel(self, invoke, confirm, state):
        with self.assertRaises(ValueError):
            turn(None, Conversation(), "pick the yellow cylinder and place it at top left corner of the green bin",
                 "execute", None, [])
        confirm.assert_called_once()
        invoke.assert_not_called()

    def test_automatic_bin_route(self):
        from planner import bin_corner_steps
        for word in ("", "anywhere "):
            steps = bin_corner_steps(f"pick the yellow cylinder and place it {word}in the green bin")
            self.assertEqual(steps, [{"tool":"hold","object":"yellow cylinder"},
                                     {"tool":"place","target":"green bin"}])


class CuboidTests(unittest.TestCase):
    @patch("planner.invoke", return_value="planned")
    def test_pink_cuboid(self, invoke):
        turn(None, Conversation(), "pick the pink cuboid and place it in green bin",
             "preview", None, [])
        invoke.assert_called_once_with(None, {"tool": "hold", "object": "purple block"},
                                       False, {"tool": "place", "target": "green bin"})
