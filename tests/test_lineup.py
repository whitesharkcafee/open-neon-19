import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import routes  # noqa: E402
import rpc  # noqa: E402
import squad  # noqa: E402
import users  # noqa: E402


@unittest.skipUnless(squad.available() and squad.SERVED.is_file(), "needs the original content")
class BestLineup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, users, "DATABASE", users.DATABASE)
        users.DATABASE = Path(folder.name) / "users.db"

    def test_apply_best_fields_the_benched_stars_again(self):
        started = squad.squad()
        number, slot = started[0][:2]
        users.move({number: squad.BENCHED})
        reply = routes.answer(13, 1, "team/lineup/1/applyBestLineup", b"", None)
        self.assertEqual({n for n, _ in rpc.decode(reply)[0]}, {1, 2, 3})     # a RosterLineup
        self.assertIn((number, slot), [c[:2] for c in squad.squad()])
        self.assertEqual(len({c[1] for c in squad.squad()}), len(squad.squad()))

    def test_refresh_replies_with_the_lineups(self):
        reply = routes.answer(13, 1, "team/refreshBestLineups/1", b"", None)
        self.assertEqual(reply, squad.lineups(squad.squad()))


if __name__ == "__main__":
    unittest.main()
