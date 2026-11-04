"""Offline checks for the shared tab lock; never connects to Chromium."""
import json
import unittest
import uuid
from unittest.mock import patch

from cdp import CDP


class FakeSocket:
    def send(self, message):
        self.message = json.loads(message)

    def recv(self):
        return json.dumps({"id": self.message["id"], "result": {}})

    def close(self):
        pass


class TabLockTests(unittest.TestCase):
    @patch("cdp.websocket.create_connection", side_effect=lambda *a, **k: FakeSocket())
    def test_same_tab_is_serialized_and_released(self, connect):
        target = "offline-" + uuid.uuid4().hex
        with CDP(target, timeout=0.1):
            with self.assertRaises(TimeoutError):
                CDP(target, timeout=0.1)
            with CDP(target + "-other", timeout=0.1):
                pass
        with CDP(target, timeout=0.1):
            pass
        self.assertEqual(connect.call_count, 3)

    def test_connection_failure_releases_tab(self):
        target = "offline-" + uuid.uuid4().hex
        with patch("cdp.websocket.create_connection", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                CDP(target, timeout=0.1)
        with patch("cdp.websocket.create_connection", return_value=FakeSocket()):
            with CDP(target, timeout=0.1):
                pass


if __name__ == "__main__":
    unittest.main()
