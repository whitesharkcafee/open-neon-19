import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import notifications
import rpc


class BalancesTest(unittest.TestCase):
    def setUp(self):
        for waiting in (notifications.pending, notifications.held):
            waiting.clear()
        notifications.paid_since[0] = False

    def test_payment_sends_the_account_once(self):
        with mock.patch.object(notifications.users, "load", return_value=rpc.integer(50, 1234)), \
                mock.patch.object(notifications.currencies, "ids", return_value={"COIN": 1}):
            notifications.queue(notifications.CAMPAIGN_REWARD, 7, {"COIN": 5})
            first = notifications.unread()
            self.assertIn(rpc.group(29, rpc.integer(50, 1234)), first)
            self.assertEqual(notifications.unread(), b"")

    def test_nothing_paid_sends_no_account(self):
        with mock.patch.object(notifications.users, "load") as load, \
                mock.patch.object(notifications.currencies, "ids", return_value={}):
            notifications.queue(notifications.CAMPAIGN_REWARD, 7, {}, card=3)
            notifications.unread()
            load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
