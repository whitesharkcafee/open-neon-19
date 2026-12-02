"""Events, chapters and node kinds: python3 -m unittest discover tests

Needs none of the game's files: what is checked here is what the server makes of
content/events.json, with a file of its own and an account in a temporary folder."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import campaigns  # noqa: E402
import events  # noqa: E402
import nodes  # noqa: E402
import routes  # noqa: E402
import rpc  # noqa: E402
import seasons  # noqa: E402
import users  # noqa: E402
from nodes.base import Currency, Field, NodeType  # noqa: E402


@nodes.register
class Gift(NodeType):
    """A kind made for the tests: a claimable amount of coins."""
    name = "gift"
    label = "Gift"
    stanza_type = 6
    fields = (Field("coins", "Coins", default=100),)
    claimed = []

    def rewards(self, node):
        return [Currency("COIN", node["coins"])]

    def claim(self, placed):
        if placed.unlocked(users.won()):
            users.complete(placed.id)
            self.claimed.append(placed.id)


def node(ident, kind="locked", x=100, y=100, **more):
    base = {"id": ident, "type": kind, "icon": "MATCH", "x": x, "y": y}
    return base | more


def gift(ident, coins=100):
    return node(ident, "gift", coins=coins)


def drill(ident, season, **more):
    return node(ident, "drill", icon="CONE", drill="tutorial_shooting", season=season, scenario=1, opponent=242,
                energy=1, coins=10, xp=1, **more)


def document():
    chapter = lambda ident, name, *listed: {"id": ident, "title": name, "map": "m_", "columns": 2, "rows": 1,
                                            "colour": "FF0000", "nodes": list(listed)}
    return {"events": [
        {"id": 1, "name": "first", "title": "first_title", "tile": "tile_A", "pack": "kickoff", "featured": True,
         "chapters": [chapter(1, "chapter_one", drill(1, 9000), gift(2, 500), node(3)),
                      chapter(2, "chapter_two", gift(10), node(11))]},
        {"id": 2, "name": "second_event", "title": "Second event", "description": "It has spaces", "tile": "tile_B",
         "pack": "kickoff", "tag": "other",
         "chapters": [chapter(3, "chapter_three", gift(20), gift(21), drill(22, 9002))]}]}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.saved = events.FILE, users.DATABASE
        events.FILE, users.DATABASE = Path(folder.name) / "events.json", Path(folder.name) / "users.db"
        self.addCleanup(lambda: (setattr(events, "FILE", self.saved[0]), setattr(users, "DATABASE", self.saved[1])))
        events.FILE.write_text(events.dump(document()))
        Gift.claimed.clear()


class Content(Base):
    def test_the_real_file_is_usable(self):
        events.FILE = ROOT / "content" / "events.json"
        self.assertEqual(events.problems(events.load()), [])

    def test_the_file_survives_saving_and_loading(self):
        text = events.dump(document())
        self.assertEqual(json.loads(text), document())
        events.save(document())
        self.assertEqual(events.load(), document())

    def test_lookups(self):
        self.assertEqual([e["name"] for e in events.listed()], ["first", "second_event"])
        self.assertEqual(events.find(21).event["name"], "second_event")
        self.assertEqual(events.find(10).chapter["id"], 2)
        self.assertIsNone(events.find(99))
        self.assertEqual(events.locate(1, 2)[1]["title"], "chapter_two")
        self.assertIsNone(events.locate(2, 1))        # chapter 1 is the first event's
        self.assertEqual(events.featured()["name"], "first")

    def test_nodes_open_one_after_another_in_their_own_chapter(self):
        self.assertTrue(events.find(1).unlocked(set()))
        self.assertFalse(events.find(2).unlocked(set()))
        self.assertTrue(events.find(2).unlocked({1}))
        self.assertTrue(events.find(10).unlocked(set()))        # a chapter of its own starts afresh
        self.assertEqual(events.find(3).following(), None)
        self.assertEqual(events.find(2).following()["id"], 3)

    def test_texts_are_published_only_when_written_out(self):
        self.assertEqual(events.strings(), {"openneon_event_2_title": "Second event",
                                             "openneon_event_2_description": "It has spaces"})

    def test_saving_a_changed_file_is_picked_up(self):
        doc = copy.deepcopy(document())
        doc["events"][1]["name"] = "renamed"
        events.save(doc)
        self.assertEqual(events.get("renamed")["id"], 2)


class Checks(Base):
    def wrong(self, change):
        doc = copy.deepcopy(document())
        change(doc)
        return "\n".join(events.problems(doc))

    def test_a_good_file_has_no_problems(self):
        self.assertEqual(events.problems(document()), [])

    def test_ids_are_used_once_in_the_whole_file(self):
        self.assertIn("node 1: the id", self.wrong(lambda d: d["events"][1]["chapters"][0]["nodes"][0].update(id=1)))
        self.assertIn("chapter 1", self.wrong(lambda d: d["events"][1]["chapters"][0].update(id=1)))
        self.assertIn("event second_event", self.wrong(lambda d: d["events"][1].update(id=1)))
        self.assertIn("node 0", self.wrong(lambda d: d["events"][0]["chapters"][0]["nodes"][0].update(id=0)))

    def test_names_and_choices(self):
        self.assertIn("name", self.wrong(lambda d: d["events"][1].update(name="not valid")))
        self.assertIn("name", self.wrong(lambda d: d["events"][1].update(name="first")))
        self.assertIn("pack", self.wrong(lambda d: d["events"][1].update(pack="nothing")))
        self.assertIn("featured", self.wrong(lambda d: d["events"][1].update(featured=True)))
        self.assertIn("colour", self.wrong(lambda d: d["events"][0]["chapters"][0].update(colour="red")))

    def test_a_node_is_checked_by_its_kind(self):
        first = lambda d: d["events"][0]["chapters"][0]["nodes"]
        self.assertIn("coins must be a whole number", self.wrong(lambda d: first(d)[1].pop("coins")))
        self.assertIn("unknown type", self.wrong(lambda d: first(d)[1].update(type="penalties")))
        self.assertIn("choose a drill", self.wrong(lambda d: first(d)[0].update(drill="no good")))

    def test_a_node_stays_on_its_map(self):
        self.assertIn("node 3", self.wrong(lambda d: d["events"][0]["chapters"][0]["nodes"][2].update(x=513)))
        self.assertEqual(self.wrong(lambda d: d["events"][0]["chapters"][0]["nodes"][2].update(x=512, y=256)), "")

    def test_a_season_serves_one_node(self):
        doc = copy.deepcopy(document())
        doc["events"][1]["chapters"][0]["nodes"][2]["season"] = 9000
        self.assertIn("another node already uses season 9000", "\n".join(events.problems(doc)))

    def test_saving_refuses_a_bad_file(self):
        doc = copy.deepcopy(document())
        doc["events"] = []
        with self.assertRaises(ValueError):
            events.save(doc)
        self.assertEqual(events.load(), document())


class Wire(Base):
    def test_every_event_is_listed(self):
        fields = [dict(v) for _, v in rpc.decode(campaigns.listing())[0]]
        self.assertEqual([(f[1], f[2], f[3], f[11], f[14]) for f in fields],
                         [(1, b"first", b"mobilemaster", 1, b"tile_A"), (2, b"second_event", b"other", 2, b"tile_B")])
        self.assertEqual(fields[1][12], b"openneon_event_2_title")      # a text written out is published under a key
        self.assertEqual(fields[0][13], b"first_title")                  # no description: the title's

    def test_chapters_of_an_event(self):
        users.complete(10)
        fields = rpc.decode(campaigns.chapters("first"))[0]
        self.assertEqual(dict(fields)[2], b"first")
        found = [dict(v) for k, v in fields if k == 3]
        self.assertEqual([c[1] for c in found], [1, 2])
        self.assertEqual([c[11] for c in found], [1, 2])                 # sort order
        self.assertEqual([(c[3], c[20], c[24], c[25]) for c in found], [(1, 1, 0, 3), (10, 11, 1, 2)])
        self.assertEqual(found[0][21], 0xFF0000)
        self.assertEqual((found[0][15], found[0][16], found[0][17]), (b"m_", b"2", b"1"))
        self.assertEqual(campaigns.chapters("nothing"), b"")

    def stanzas(self, campaign, chapter):
        fields = rpc.decode(campaigns.stanzas(campaign, chapter))[0]
        listing = dict(fields[0][1])
        return listing, [dict(v) for k, v in fields[0][1] if k == 5]

    def test_the_map_of_a_chapter(self):
        listing, found = self.stanzas(2, 3)
        self.assertEqual((listing[1], listing[2], listing[4]), (2, b"second_event", b"chapter_three"))
        self.assertEqual([(s[1], s[2], s[5], s[10], s[21]) for s in found],
                         [(20, b"second_event_20", 6, 1, 100), (21, b"second_event_21", 6, 0, 100),
                          (22, b"second_event_22", 2, 0, 100)])
        self.assertEqual(dict(found[0][23])[1], 21)                         # the one after it
        self.assertNotIn(23, found[2])
        self.assertEqual(found[2][6], 9002)                                 # the drill's season
        self.assertEqual(found[1][15], b"chapter_three")                    # no title of its own: the chapter's

    def test_progress_opens_the_next_node(self):
        users.complete(20)
        _, found = self.stanzas(2, 3)
        self.assertEqual([(s[10], s[11]) for s in found], [(1, 1), (1, 0), (0, 0)])

    def test_unknown_maps_are_empty(self):
        self.assertEqual(campaigns.stanzas(2, 1), b"")
        self.assertEqual(campaigns.stanzas(9, 1), b"")

    def test_seasons_follow_the_drills_of_every_event(self):
        listed = [dict(v)[1] for k, v in rpc.decode(seasons.listing())[0] if k == 3]
        self.assertEqual(listed, [9000, 9002])


class Claims(Base):
    def claim(self, name, ident):
        call = routes.OVERRIDES
        path = f"campaign/x/chapter/y/stanza/{name}_{ident}/claimReward"
        for pattern, function, _ in call:
            if found := pattern.fullmatch(path):
                return function(routes.Call(13, 0, path, found, b""))

    def test_a_claim_goes_to_the_node_of_that_name(self):
        self.claim("second_event", 20)
        self.assertEqual(Gift.claimed, [20])
        self.assertIn(20, users.won())

    def test_a_node_of_another_event_is_not_claimed(self):
        self.claim("first", 20)
        self.assertEqual(Gift.claimed, [])

    def test_a_node_still_locked_is_not_claimed(self):
        self.claim("second_event", 21)
        self.assertEqual(Gift.claimed, [])

    def test_the_kinds_are_registered_in_order(self):
        self.assertEqual(list(nodes.KINDS)[:3], ["drill", "player", "locked"])


if __name__ == "__main__":
    unittest.main()
