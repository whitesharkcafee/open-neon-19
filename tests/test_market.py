"""The transfer market: python3 -m unittest discover tests

Needs none of the game's files."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import market  # noqa: E402
import notifications  # noqa: E402
import rpc  # noqa: E402
import squad  # noqa: E402
import users  # noqa: E402

CARD = 1000007


class Market(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now = 1_800_000_000
        for target, name, new in (
                (users, "DATABASE", Path(folder.name) / "users.db"),
                (market, "pool", lambda: [CARD]),
                (market, "ratings", lambda cards: {c: (60, 25, 1, 14) for c in cards}),
                (squad, "shown", lambda definition, level: definition),
                (squad, "card", lambda number, definition, taken={}: rpc.integer(1, number)),
                (squad, "owned", lambda: [(n, squad.BENCHED, d, 60) for n, d in users.won_cards()
                                          if not users.trained().get(n, (0, 1, False))[2]]),
                (market.time, "time", lambda: self.now)):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        notifications.pending.clear()
        market.delivered.clear()

    def listed(self):
        reply = dict(rpc.decode(market.search(rpc.integer(1, 1)))[0])
        return [dict(auction) for _, auction in reply[3]]

    def mail(self):
        with users.database() as db:
            return [(m["id"], m["kind"], m["coins"]) for m in db.execute("SELECT * FROM mail ORDER BY id")]

    def test_the_traders_keep_the_market_stocked_as_time_passes(self):
        self.assertEqual(len(self.listed()), market.PAGE)
        self.now += 86400
        self.assertTrue(all(a[2] > self.now * 1000 for a in self.listed()))

    def test_buying_costs_the_price_and_gives_the_card(self):
        auction = self.listed()[0]
        users.receive({"COIN": 10**7})
        before = users.balance("COIN")
        reply = dict(rpc.decode(market.buy(rpc.integer(1, auction[1])))[0])
        self.assertEqual(reply[2], before - auction[6])
        self.assertEqual(users.cards(), [CARD])
        self.assertEqual(dict(reply[1])[8], market.SOLD)

    def test_a_bid_is_beaten_or_wins_and_is_collected_once(self):
        auction = self.listed()[0]
        users.receive({"COIN": 10**7})
        before = users.balance("COIN")
        amount = auction[6] - 1
        market.bid(rpc.integer(1, auction[1]) + rpc.integer(2, amount))
        self.assertEqual(users.balance("COIN"), before - amount)
        self.now += 86400
        market.advance()
        (ident, kind, coins), = self.mail()
        market.collect(ident)
        market.collect(ident)
        if kind == market.WON:
            self.assertEqual(users.cards(), [CARD])
        else:
            self.assertEqual((kind, coins, users.balance("COIN")), (market.OUTBID, amount, before))

    def sell(self, price):
        number = users.grant(CARD)
        market.sell(rpc.integer(1, price) + rpc.integer(2, price) + rpc.integer(3, 3600000) + rpc.integer(4, number))
        self.assertEqual(squad.owned(), [])
        self.now += 7200
        market.advance()
        (ident, kind, coins), = self.mail()
        before = users.balance("COIN")
        market.collect(ident)
        return kind, users.balance("COIN") - before

    def test_a_cheap_listing_sells_for_its_price_less_the_fee(self):
        self.assertEqual(self.sell(100), (market.SOLD_MAIL, 90))
        self.assertEqual(squad.owned(), [])

    def test_the_length_of_a_sale_comes_in_milliseconds(self):
        number = users.grant(CARD)
        reply = dict(rpc.decode(market.sell(rpc.integer(2, 100) + rpc.integer(3, 14400000) + rpc.integer(4, number)))[0])
        self.assertEqual((reply[2], reply[11]), ((self.now + 4 * 3600) * 1000, 240))

    def test_a_dear_listing_comes_back_unsold(self):
        self.assertEqual(self.sell(10**6), (market.EXPIRED, 0))
        self.assertEqual(len(squad.owned()), 1)

    def test_mail_is_sent_once_to_a_client(self):
        number = users.grant(CARD)
        market.sell(rpc.integer(2, 100) + rpc.integer(4, number))
        self.now += 7200
        market.deliver()
        market.deliver()
        self.assertEqual(len(notifications.pending), 1)
        market.relaunched()
        market.deliver()
        self.assertEqual(len(notifications.pending), 2)

    def test_search_filters(self):
        row = {"top": None, "start": 100, "buy": 500, "seller": 1}
        about = (60, 25, 1, 14)
        self.assertTrue(market.fits(row, about, {"ratingMin": "55", "position": "25|27"}))
        self.assertFalse(market.fits(row, about, {"ratingMax": "55"}))
        self.assertFalse(market.fits(row, about, {"buyNowPriceMax": "400"}))
        self.assertTrue(market.fits(row, about, {"program": "TOTW"}))


if __name__ == "__main__":
    unittest.main()
