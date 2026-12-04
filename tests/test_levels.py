"""Manager levels: python3 -m unittest discover tests

Needs none of the game's files."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import levels  # noqa: E402
import notifications  # noqa: E402
import rpc  # noqa: E402
import squad  # noqa: E402
import users  # noqa: E402

TABLE = [(1, 0, 80), (2, 20, 81), (3, 50, 82), (4, 100, 83)]
DOC = {"every": [{"item": "COIN", "amount": 100}], "levels": {"3": [{"item": "COIN", "amount": 7}]}}


class Levelling(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(users, "DATABASE", Path(folder.name) / "users.db"),
                      mock.patch.object(levels, "table", return_value=TABLE),
                      mock.patch.object(levels, "load", return_value=DOC),
                      mock.patch.object(squad, "available", return_value=False),
                      mock.patch.object(notifications.currencies, "ids", return_value={"COIN": 1})):
            patch.start()
            self.addCleanup(patch.stop)
        for waiting in (notifications.pending, notifications.held, notifications.packs.contents):
            waiting.clear()

    def account(self):
        with users.database() as db:
            return dict(db.execute("SELECT * FROM users").fetchone())

    def test_too_little_xp_changes_nothing(self):
        notifications.level_up()
        self.assertEqual(self.account()["level"], 1)
        self.assertEqual(notifications.pending, [])

    def test_levels_passed_are_paid_once_with_one_alert(self):
        coins = self.account()["coins"]
        users.reward(0, 50)             # 12 + 50: level 3
        notifications.level_up()
        notifications.level_up()
        user = self.account()
        self.assertEqual((user["level"], user["coins"] - coins), (3, 107))
        self.assertEqual(len(notifications.pending), 1)
        alert = dict(rpc.decode(notifications.pending[0])[0])
        self.assertEqual((alert[2], alert[3]), (notifications.LEVEL_UP, 3))
        self.assertEqual(levels.energy_cap(user["level"]), 62)

    def test_a_level_that_gives_nothing_is_still_announced(self):
        users.reward(0, 10)
        with mock.patch.object(levels, "load", return_value={"every": [], "levels": {}}):
            notifications.level_up(later=True)
        self.assertEqual(len(notifications.held), 1)
        self.assertNotIn(20, dict(rpc.decode(notifications.held[0])[0]))

    def test_the_file(self):
        self.assertEqual(levels.problems(DOC), [])
        for wrong in ({"item": "XP", "amount": 1}, {"item": "COIN", "amount": 0}, {"coins": 1}):
            self.assertTrue(levels.problems({"every": [wrong], "levels": {}}), wrong)
        self.assertTrue(levels.problems({"every": [], "levels": {"1": []}}))


class ShippedFile(unittest.TestCase):
    def test_is_usable_and_saves_as_written(self):
        with mock.patch.object(squad, "available", return_value=False):
            self.assertEqual(levels.problems(levels.load()), [])
        self.assertEqual(levels.dump(levels.load()), levels.FILE.read_text())


if __name__ == "__main__":
    unittest.main()
