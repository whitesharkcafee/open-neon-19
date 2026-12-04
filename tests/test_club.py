"""The club's looks and the preferences: python3 -m unittest discover tests

Needs none of the game's files."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import club  # noqa: E402
import routes  # noqa: E402
import rpc  # noqa: E402
import users  # noqa: E402


class Club(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(users, "DATABASE", Path(folder.name) / "users.db")
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, route, payload=b""):
        return routes.answer(13, 1, route, payload, None)

    def loaded(self):
        return dict(rpc.decode(users.load())[0])

    def test_choices_are_loaded_again(self):
        self.assertEqual([self.loaded()[n] for n in (16, 20, 70)], [1, users.TEAM, 0])
        for route in ("user/team/set?teamId=243", "user/logo/set/4", "user/uniform/set/9"):
            self.assertEqual(self.call(route), b"")
        self.assertEqual([self.loaded()[n] for n in (16, 20, 70)], [4, 243, 9])

    def test_preferences_come_back_as_saved(self):
        self.assertEqual(self.call("user/settings"), b"")
        saved = rpc.integer(1, 1) + rpc.integer(17, 0)
        self.call("user/settings/set", saved)
        self.assertEqual(self.call("user/settings"), saved)

    def test_logos_are_opened_once_for_each_picture_held(self):
        xml = "".join(f'<logo id="{n}"><element begin-image="{image}"/></logo>' for n, image in (
            (1, "logosmall_DEFAULT"), (2, "logosmall_DEFAULT"), (3, "legacylogo17_S1_RED"),
            (4, "${context._team.teamLogo}"), (34, "legacylogo18_S2_FF"), (35, "legacylogo18_S2_NONE")))
        renamed, opened = club.logos(xml, {"logosmall_DEFAULT", "logosmall_FF", "logosmall_FFS2"})
        self.assertIn('"logosmall_FFS2"', renamed)
        self.assertEqual(opened, [1, 4, 34])


if __name__ == "__main__":
    unittest.main()
