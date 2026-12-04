"""The news: the window the game opens when there is something it has not shown yet.

content/news.json holds it (edited by hand or with tools/event_editor.py):

    news  id, date (seconds since 1970: the game shows the window when an item is
          dated after the last one it showed), title, text, picture (PICTURES),
          layout (LAYOUTS) and, optional, button (its words), opens (OPENS) and
          hidden (kept in the file, not sent)

Titles, texts and button words are published for the game by
tools/gather_content.py; an item is sent only once what is published says the same
as the file. The file is read afresh when it changes.

A news item is a notification (notifications.py) of type SYSTEM_NEWS_V2:
Notification {1 id, 2 type, 3 typeRefId (the date), 6 sent, 7 expires,
10 displayList: NotificationDisplay {1 type, 5 icon (its thumbnail), 8 binding (the
layout)}, 24 variant: Variant {4 stringValue}}, whose string is JSON {title, body,
banner, buttonTitle, buttonAction, bannerAction}: text keys, a picture and where a
tap leads. The client keeps the date of the last news it showed
(newsMessageTimestamp) and opens the window (NewsAlert) if one is later; it only
does so past its introduction (users.INTRO_DONE).
"""
import json
import sqlite3
import time
from pathlib import Path

import notifications
import rpc

FILE = Path(__file__).resolve().parent.parent / "content" / "news.json"
PUBLISHED = Path(__file__).resolve().parent / "content" / "13" / "res" / "db_EN_US"
SYSTEM_NEWS_V2 = 0x20E
ICON = "motdicon_MOTD_EA_LOGO"
PICTURES = {"motdbanner_MOTD_GENERIC": "General", "motdbanner_MOTD_GENERIC2": "General 2",
            "motdbanner_MOTD_GENERIC_PLAYERS": "Players", "motdbanner_MOTD_GENERIC_LEAGUES": "Leagues",
            "motdbanner_MOTD_GENERIC_SKILLBOOSTS": "Skill boosts", "motdbanner_MOTD_LEAGUES": "Leagues 2",
            "motdbanner_MOTD_TOTW": "Team of the Week", "motdbanner_MOTD_VSATTACK": "VS Attack",
            "motdbanner_MOTD_VSATTACK2": "VS Attack 2", "motdbanner_MOTD_WCD": "World Cup",
            "motdbanner_MOTD_FUTHEAD": "FUTHead"}
LAYOUTS = {"news_BANNER_WITH_LINK": "Picture above the text", "news_FULL_SIZE_BANNER": "Picture only"}
OPENS = {"home": ("Main menu", "nav://MAINMENU"), "store": ("Store", "nav://Store")}
HOME = "MainNavigationName_Home"            # the game's own words for the button
delivered = set()                           # (id, date) the running client has
_cache = {}


def load() -> dict:
    if not FILE.is_file():
        return {"news": []}
    stat = FILE.stat()
    key = (FILE, stat.st_mtime_ns, stat.st_size)
    if _cache.get("key") != key:
        _cache.update(key=key, doc=json.loads(FILE.read_text()))
    return _cache["doc"]


def problems(doc: dict) -> list:
    """What is wrong with the contents of the file, in words."""
    wrong, seen = [], set()
    for item in doc.get("news", []):
        label = f"news “{item.get('title') or '(no title)'}”"
        ident = item.get("id")
        if not isinstance(ident, int) or ident <= 0 or ident in seen:
            wrong.append(f"{label}: the id must be a positive number used once")
        seen.add(ident)
        if not str(item.get("title", "")).strip():
            wrong.append(f"{label}: it needs a title")
        if not isinstance(item.get("date"), int) or not 0 < item["date"] < 2**31:
            wrong.append(f"{label}: the date is not usable")
        for field, known in (("picture", PICTURES), ("layout", LAYOUTS)):
            if item.get(field) not in known:
                wrong.append(f"{label}: unknown {field}")
        if item.get("opens", "home") not in OPENS:
            wrong.append(f"{label}: the button cannot lead there")
    return wrong


def save(doc: dict):
    FILE.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def _key(item: dict, field: str) -> str:
    return f"openneon_news_{item['id']}_{field}"


def texts(item: dict) -> dict:
    """{key: words} of an item."""
    found = {_key(item, "title"): item["title"], _key(item, "text"): item.get("text", "")}
    if item.get("button"):
        found[_key(item, "button")] = item["button"]
    return found


def strings() -> dict:
    return {key: words for item in load()["news"] for key, words in texts(item).items()}


def published(item: dict) -> bool:
    """Whether the game's files say what the item does."""
    if not PUBLISHED.is_file():
        return False
    db = sqlite3.connect(f"file:{PUBLISHED}?mode=ro", uri=True)
    try:
        return all(db.execute("SELECT data FROM db_EN_US WHERE id = ?", (key,)).fetchone() == (words.strip(),)
                   for key, words in texts(item).items())
    finally:
        db.close()


def notification(item: dict) -> bytes:
    goes = OPENS[item.get("opens", "home")][1]
    shown = json.dumps({"title": _key(item, "title"), "body": _key(item, "text"), "banner": item["picture"],
                        "buttonTitle": _key(item, "button") if item.get("button") else HOME,
                        "buttonAction": goes, "bannerAction": goes})
    now = int(time.time())
    return (rpc.integer(1, notifications.new_id()) + rpc.integer(2, SYSTEM_NEWS_V2) + rpc.integer(3, item["date"])
            + rpc.integer(6, item["date"]) + rpc.integer(7, now + 30 * 86400)
            + rpc.group(10, rpc.integer(1, SYSTEM_NEWS_V2) + rpc.blob(5, ICON) + rpc.blob(8, item["layout"]))
            + rpc.group(24, rpc.blob(4, shown)))


def relaunched():
    """A client just started has none of the news."""
    delivered.clear()


def deliver():
    """Queue the news the client does not have yet, the latest first."""
    for item in sorted(load()["news"], key=lambda n: n["date"], reverse=True):
        mark = (item["id"], item["date"])
        if not item.get("hidden") and mark not in delivered and published(item):
            delivered.add(mark)
            notifications.pending.append(notification(item))
