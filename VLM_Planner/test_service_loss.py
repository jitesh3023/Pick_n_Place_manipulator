import unittest
from unittest.mock import Mock, patch
from conversation import call


class ServiceLossTests(unittest.TestCase):
    def test_disappeared_task_is_not_replayed(self):
        node = Mock()
        client = Mock()
        node.create_client.side_effect = [client, Mock()]
        client.wait_for_service.side_effect = [True, False]
        client.service_is_ready.return_value = False
        future = client.call_async.return_value
        future.done.return_value = False
        with patch.dict("sys.modules", {"rclpy": Mock(), "moveit_msgs.srv": Mock()}), self.assertRaisesRegex(SystemExit, "disappeared"):
            call(node, Mock(), "/pick_place", Mock(), 900)
        client.call_async.assert_called_once()
        future.cancel.assert_called_once()
        node.destroy_client.assert_any_call(client)

    def test_moveit_loss_while_task_is_live(self):
        node, client, scene = Mock(), Mock(), Mock()
        node.create_client.side_effect = [client, scene]
        scene.wait_for_service.side_effect = [True, False]
        scene.service_is_ready.return_value = False
        future = client.call_async.return_value
        future.done.return_value = False
        with patch.dict("sys.modules", {"rclpy": Mock(), "moveit_msgs.srv": Mock()}):
            with self.assertRaisesRegex(SystemExit, "MoveIt disappeared"):
                call(node, Mock(), "/pick_place", Mock(), 900)
        client.call_async.assert_called_once()
        future.cancel.assert_called_once()
        node.destroy_client.assert_any_call(scene)
