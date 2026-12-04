"""The news: python3 -m unittest discover tests

Needs none of the game's files."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import news  # noqa: E402
import notifications  # noqa: E402
import rpc  # noqa: E402
import users  # noqa: E402

ITEM = {"id": 3, "date": 1_800_000_000, "title": "Hello", "text": "World", "picture": "motdbanner_MOTD_GENERIC",
        "layout": "news_BANNER_WITH_LINK", "opens": "store"}


class News(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, new in (("FILE", Path(folder.name) / "news.json"), ("PUBLISHED", Path(folder.name) / "en")):
            patch = mock.patch.object(news, name, new)
            patch.start()
            self.addCleanup(patch.stop)
        notifications.pending.clear()
        news.delivered.clear()
        news.save({"news": [ITEM]})

    def publish(self):
        db = sqlite3.connect(news.PUBLISHED)
        db.execute("CREATE TABLE db_EN_US (id TEXT PRIMARY KEY, data TEXT)")
        db.executemany("INSERT INTO db_EN_US VALUES (?, ?)", news.strings().items())
        db.commit()
        db.close()

    def test_it_is_sent_only_once_published(self):
        news.deliver()
        self.assertEqual(notifications.pending, [])
        self.publish()
        news.deliver()
        news.deliver()
        self.assertEqual(len(notifications.pending), 1)
        news.relaunched()
        news.deliver()
        self.assertEqual(len(notifications.pending), 2)

    def test_what_the_client_reads(self):
        sent = dict(rpc.decode(news.notification(ITEM))[0])
        self.assertEqual((sent[2], sent[3]), (news.SYSTEM_NEWS_V2, ITEM["date"]))
        self.assertEqual(dict(sent[10])[8], b"news_BANNER_WITH_LINK")
        shown = json.loads(dict(sent[24])[4])
        self.assertEqual((shown["title"], shown["buttonAction"]), ("openneon_news_3_title", "nav://Store"))

    def test_the_introduction_is_over(self):
        """Without this key the client drops the news unshown."""
        settings = json.loads((ROOT / "server" / "data" / "settings.json").read_text())
        self.assertIn(settings["unlock_key_whitelist_prefix_tutorial"] + "IntroFlowCompletedKey", users.UNLOCKED)
        self.assertIn(users.INTRO_DONE.encode(), users.unlock_keys())

    def test_hidden_items_stay_home(self):
        news.save({"news": [{**ITEM, "hidden": True}]})
        self.publish()
        news.deliver()
        self.assertEqual(notifications.pending, [])

    def test_problems(self):
        self.assertEqual(news.problems({"news": [ITEM]}), [])
        self.assertTrue(news.problems({"news": [{**ITEM, "title": " "}]}))


if __name__ == "__main__":
    unittest.main()
