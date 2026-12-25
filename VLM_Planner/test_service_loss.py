import unittest
from unittest.mock import Mock, patch
from conversation import call


class ServiceLossTests(unittest.TestCase):
    def test_disappeared_task_is_not_replayed(self):
        node = Mock()
        client = node.create_client.return_value
        client.wait_for_service.side_effect = [True, False]
        client.service_is_ready.return_value = False
        future = client.call_async.return_value
        future.done.return_value = False
        with patch.dict("sys.modules", rclpy=Mock()), self.assertRaisesRegex(SystemExit, "disappeared"):
            call(node, Mock(), "/pick_place", Mock(), 900)
        client.call_async.assert_called_once()
        future.cancel.assert_called_once()
        node.destroy_client.assert_called_once_with(client)
