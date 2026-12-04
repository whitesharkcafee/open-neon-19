"""The store's file: python3 -m unittest discover tests

Needs none of the game's files."""
import copy
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import squad  # noqa: E402
import store  # noqa: E402


class StoreFile(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((ROOT / "content" / "store.json").read_text())
        patch = mock.patch.object(squad, "available", return_value=False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_file_is_usable_and_saves_as_written(self):
        self.assertEqual(store.problems(self.doc), [])
        self.assertEqual(store.dump(self.doc), (ROOT / "content" / "store.json").read_text())

    def test_saved_changes_are_read_back_and_their_texts_published(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(store, "FILE", Path(folder) / "store.json"):
            store.save(self.doc)
            self.doc["categories"][0]["offers"][0].update(title="Big pack", price=7)
            store.save(self.doc)
            offer = store.offers()[0]
            self.assertEqual(offer.price, 7)
            self.assertEqual(store.strings()[offer.title], "Big pack")

    def changed(self, **values):
        doc = copy.deepcopy(self.doc)
        doc["categories"][0]["offers"][0].update(values)
        return store.problems(doc)

    def test_what_cannot_be_sold_is_refused(self):
        for key, value in (("price", 0), ("cards", 12), ("currency", "XP"), ("art", "nothing"), ("tile", "nothing"),
                           ("title", ""), ("id", 1), ("players", "some"), ("max_rating", 1), ("kinds", ["tin"]),
                           ("trade", "maybe"), ("variety", 1000)):
            self.assertTrue(self.changed(**{key: value}), key)
        twice = copy.deepcopy(self.doc)
        twice["categories"][0]["offers"] *= 2
        self.assertTrue(store.problems(twice))
        self.assertTrue(store.problems({"categories": []}))

    def test_a_second_price_in_the_other_currency(self):
        self.assertEqual(self.changed(second={"currency": "CASH", "price": 5}), [])
        for second in ({"currency": "COIN", "price": 5}, {"currency": "CASH", "price": 0},
                       {"currency": "XP", "price": 5}, {"price": 5}, 5):
            self.assertTrue(self.changed(second=second), second)

    def test_a_card_can_be_held_more_than_once(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(store.users, "DATABASE", Path(folder) / "users.db"):
            old = sqlite3.connect(store.users.DATABASE)       # from when it could not
            old.execute("CREATE TABLE cards (user INTEGER NOT NULL, definition INTEGER NOT NULL, "
                        "PRIMARY KEY (user, definition))")
            old.execute("CREATE TABLE training (user INTEGER NOT NULL, definition INTEGER NOT NULL, "
                        "xp INTEGER NOT NULL, level INTEGER NOT NULL, fed INTEGER NOT NULL, "
                        "PRIMARY KEY (user, definition))")
            old.executemany("INSERT INTO cards VALUES (1, ?)", [(70,), (50,)])
            old.execute("INSERT INTO training VALUES (1, 50, 9, 2, 0)")
            old.commit()
            old.close()
            with mock.patch.object(squad, "pick", return_value=[]):
                self.assertEqual(store.users.won_cards(), [(12, 70), (13, 50)])
            self.assertEqual(store.users.trained(), {13: (9, 2, False)})
            self.assertEqual(store.users.grant(50), 14)
            self.assertEqual(store.users.cards(), [70, 50, 50])
            store.users.train(14, 4, 3, 0, {}, [13])
            store.users.revoke(50)              # the copy not spent
            self.assertEqual(store.users.won_cards(), [(12, 70), (13, 50)])
            self.assertEqual(store.users.trained(), {13: (0, 1, True)})

    def test_gems_are_a_balance_of_older_accounts_too(self):
        self.assertEqual(self.changed(currency="CASHGEM", second={"currency": "CASH", "price": 5}), [])
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(store.users, "DATABASE", Path(folder) / "users.db"):
            old = sqlite3.connect(store.users.DATABASE)
            old.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, created INTEGER NOT NULL, name TEXT NOT NULL, "
                        "coins INTEGER NOT NULL, cash INTEGER NOT NULL, stamina INTEGER NOT NULL, "
                        "xp INTEGER NOT NULL, level INTEGER NOT NULL, rating INTEGER NOT NULL)")
            old.execute("INSERT INTO users VALUES (1, 0, 'me', 1, 2, 3, 4, 5, 6)")
            old.commit()
            old.close()
            self.assertFalse(store.users.pay("CASHGEM", 1))
            store.users.receive({"CASHGEM": 10})
            self.assertTrue(store.users.pay("CASHGEM", 4))
            with store.users.database() as db:
                self.assertEqual(tuple(db.execute("SELECT name, coins, gems FROM users").fetchone()), ("me", 1, 6))

    def test_each_button_charges_its_own_price(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(store, "FILE", Path(folder) / "store.json"):
            offer = self.doc["categories"][0]["offers"][0]
            offer.update(currency="COIN", price=9, second={"currency": "CASH", "price": 5})
            store.save(self.doc)
            with mock.patch.object(store, "draw", return_value=[]), \
                    mock.patch.object(store.users, "pay", return_value=False) as pay:
                self.assertIsNone(store.buy(offer["id"], 2))
                store.buy(offer["id"])
                store.buy(offer["id"], 1)
            self.assertEqual(pay.call_args_list, [mock.call("COIN", 9), mock.call("CASH", 5)])

    def test_chosen_players_and_packs_without_any(self):
        self.assertEqual(self.changed(players="chosen", cards=3, chosen=[1, 2, 3]), [])
        self.assertTrue(self.changed(players="chosen", cards=3, chosen=[1, 2]))
        self.assertTrue(self.changed(players="none"))
        self.assertEqual(self.changed(players="none", contents=[{"item": "COIN", "amount": 5}]), [])
        self.assertEqual(store.pool({"players": "chosen", "chosen": [7, 8]}), [7, 8])
        self.assertEqual(store.pool({"players": "none"}), [])


if __name__ == "__main__":
    unittest.main()
