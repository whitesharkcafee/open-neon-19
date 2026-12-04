import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import currencies  # noqa: E402
import rpc  # noqa: E402
import squad  # noqa: E402
import training  # noqa: E402
import users  # noqa: E402


@unittest.skipUnless(squad.available() and squad.SERVED.is_file(), "needs the original content")
class Training(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, users, "DATABASE", users.DATABASE)
        users.DATABASE = Path(folder.name) / "users.db"
        self.item = currencies.items()["TRAINING_XP_1000"][0]

    def payload(self, amount):
        return rpc.group(2, rpc.integer(1, self.item) + rpc.integer(2, amount))

    def test_an_icon_trained_to_master_gets_its_picture(self):
        # The definition is in the served database, below the ids the client looks
        # up elsewhere. Other cards keep theirs: the layouts follow their rating.
        shearer, neymar = 10000051, 10190871        # an elite Icon (89), a master (90)
        self.assertEqual(squad.shown(shearer, 1), shearer)
        self.assertEqual(squad.shown(shearer, 2), squad.tier_id(shearer))
        self.assertEqual(squad.shown(neymar, 11), neymar)
        self.assertLess(max(squad.tier_id(m * 1000000 + 999999) for m in squad.MASTERS), 19500000)

    def test_items_raise_the_card_and_are_spent(self):
        users.receive({"TRAINING_XP_1000": 3, "COIN": 1000000})
        before = squad.owned()[0]
        training.train(before[0], self.payload(2))
        self.assertGreater(squad.owned()[0][3], before[3])
        self.assertEqual(users.items(), {"TRAINING_XP_1000": 1})

    def test_a_negative_item_id_is_read_as_the_client_sends_it(self):
        users.receive({"TRAINING_XP_1000": 1, "COIN": 1000000})
        self.assertLess(self.item, 0)
        sent = rpc.group(2, rpc.integer(1, self.item & 0xFFFFFFFF) + rpc.integer(2, 1))
        training.train(squad.owned()[0][0], sent)
        self.assertEqual(users.items(), {})

    def test_copies_of_a_card_are_trained_apart(self):
        users.receive({"TRAINING_XP_1000": 3, "COIN": 1000000})
        definition = squad.owned()[0][2]
        copy = users.grant(definition)
        training.train(copy, self.payload(2))
        ratings = {n: rating for n, _, held, rating in squad.owned() if held == definition}
        self.assertGreater(ratings[copy], ratings[1])
        self.assertEqual(rpc.decode(squad.opened(definition))[0][0], (1, copy))

    def test_nothing_changes_without_the_items(self):
        before = squad.owned()
        training.train(before[0][0], self.payload(1))
        self.assertEqual(squad.owned(), before)


if __name__ == "__main__":
    unittest.main()
