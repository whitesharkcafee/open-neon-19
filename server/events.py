"""The events of the game: what the menu opens, as content/events.json holds them
(edited by hand or with tools/event_editor.py).

    event    a campaign, with its own tile and card pack: id, name, tag, title, description,
             tile (the tile's picture), pack (packs.py), optional featured (the main menu's
             centre tile opens it; one event only), chapters
    chapter  a map: id, title, description, map (the names of its picture's tiles, up to
             which comes their number), columns and rows of 256 pixel tiles, colour
             (hex, for the lines), nodes
    node     a place on the map: id, type, icon, x, y, optional title and description,
             and what its type asks for (nodes/)

The nodes of a chapter open one after another, in the order listed. Ids are
numbers that stay with what they name for good (progress is saved under a node's id)
and are used once in the whole file, per sort of thing. A title or description is a
text, or the key of a text the game has.

The file is read afresh when it changes, so the server follows edits at once; what the
client reads from published files (rewards listed on a panel, energy, texts) also
needs tools/gather_content.py. The structures returned belong to the cache: copy
them before changing them.
"""
import json
import re
from pathlib import Path
from typing import NamedTuple

import nodes
import packs
from nodes.base import MAX_ID, PREVIEWS  # noqa: F401  (PREVIEWS is used by the gatherer)

FILE = Path(__file__).resolve().parent.parent / "content" / "events.json"
ICONS = ("CONE", "PLAYER", "MATCH")
TILE = 256                  # pixels of a tile of a map's picture
TAG = "mobilemaster"        # server/data/settings.json: mobilemaster_campaign_name_tag


class Placed(NamedTuple):
    """A node with the chapter and event it belongs to."""
    event: dict
    chapter: dict
    node: dict

    @property
    def id(self) -> int:
        return self.node["id"]

    @property
    def kind(self):
        return nodes.kind(self.node)

    def _order(self) -> list:
        return self.chapter["nodes"]

    def unlocked(self, won: set) -> bool:
        """Whether it is open: it is the first, or the one before it has been won."""
        order = self._order()
        at = order.index(self.node)
        return at == 0 or order[at - 1]["id"] in won

    def following(self):
        """The node that opens after it, or None."""
        order = self._order()
        at = order.index(self.node)
        return order[at + 1] if at + 1 < len(order) else None


_cache = {}


def load() -> dict:
    stat = FILE.stat()
    key = (FILE, stat.st_mtime_ns, stat.st_size)
    if _cache.get("key") != key:
        _cache.update(key=key, doc=json.loads(FILE.read_text()))
    return _cache["doc"]


def listed() -> list:
    """The events, in the order the menu lists them."""
    return load()["events"]


def get(name: str):
    return next((e for e in listed() if e["name"] == name), None)


def locate(campaign: int, chapter: int):
    """(event, chapter) by the ids the client uses, or None."""
    for event in listed():
        if event["id"] == campaign:
            return next(((event, c) for c in event["chapters"] if c["id"] == chapter), None)
    return None


def featured():
    """The event the main menu's centre tile opens (the first marked, else the first)."""
    return next((e for e in listed() if e.get("featured")), (listed() or [None])[0])


def placements(chapter=None) -> list:
    """Every node, as Placed, event by event and chapter by chapter (or one chapter's)."""
    return [Placed(event, c, node) for event in listed() for c in event["chapters"]
            if chapter is None or c is chapter for node in c["nodes"]]


def find(stanza: int):
    """The node with this id (ids are used once in the file), or None."""
    return next((p for p in placements() if p.id == stanza), None)


# --- texts ---------------------------------------------------------------------

def text_key(owner: str, record: dict, field: str) -> str:
    """The key of a title or description: as written if it is one of the game's (no
    spaces, has an underscore), else the key its text is published under."""
    value = record.get(field, "")
    if not value or ("_" in value and " " not in value):
        return value
    return f"openneon_{owner}_{record['id']}_{field}"


def records():
    """(owner, record) of everything that has texts."""
    for event in listed():
        yield "event", event
        for chapter in event["chapters"]:
            yield "chapter", chapter
            for node in chapter["nodes"]:
                yield "node", node


def strings() -> dict:
    """{key: text} for the texts written out in full, which the gatherer publishes."""
    found = {}
    for owner, record in records():
        for field in ("title", "description"):
            if (key := text_key(owner, record, field)) and key != record[field]:
                found[key] = record[field]
    return found


# --- checking and saving ---------------------------------------------------------

def _id_problem(label: str, record: dict, seen: set):
    ident = record.get("id")
    if not isinstance(ident, int) or isinstance(ident, bool) or not 0 < ident <= MAX_ID or ident in seen:
        return f"{label}: the id must be a number from 1 to {MAX_ID} used once"
    return None


def problems(doc: dict) -> list:
    """What is wrong with the contents of the file, in words (nothing if it can be used)."""
    found, names, unique = [], set(), set()
    seen = {"event": set(), "chapter": set(), "node": set()}

    def check_id(owner, label, record):
        if message := _id_problem(label, record, seen[owner]):
            found.append(message)
        seen[owner].add(record.get("id"))

    if not isinstance(doc.get("events"), list) or not doc["events"]:
        return ["the file needs at least one event"]
    if sum(1 for e in doc["events"] if e.get("featured")) > 1:
        found.append("only one event can be featured")
    for event in doc["events"]:
        label = f"event {event.get('name', event.get('id'))}"
        check_id("event", label, event)
        if not re.fullmatch(r"\w+", str(event.get("name", ""))) or event["name"] in names:
            found.append(f"{label}: the name must be letters, digits and underscores, used once")
        names.add(event.get("name"))
        for key in ("title", "tile"):
            if not event.get(key):
                found.append(f"{label}: {key} is missing")
        if event.get("pack") not in packs.PACKS:
            found.append(f"{label}: pack must be one of {', '.join(packs.PACKS)}")
        if not event.get("chapters"):
            found.append(f"{label}: it needs a chapter")
        for chapter in event.get("chapters", []):
            found += _chapter_problems(chapter, check_id, seen, unique)
    return found


def _chapter_problems(chapter, check_id, seen, unique) -> list:
    found, label = [], f"chapter {chapter.get('id')}"
    check_id("chapter", label, chapter)
    for key in ("columns", "rows"):
        if not isinstance(chapter.get(key), int) or chapter[key] < 1:
            found.append(f"{label}: {key} must be a whole number")
    for key in ("title", "map"):
        if not chapter.get(key):
            found.append(f"{label}: {key} is missing")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", str(chapter.get("colour", ""))):
        found.append(f"{label}: colour must be six hex digits")
    if not chapter.get("nodes"):
        found.append(f"{label}: it needs a node")
    width, height = (chapter.get(k, 0) * TILE if isinstance(chapter.get(k), int) else 0 for k in ("columns", "rows"))
    for node in chapter.get("nodes", []):
        name = f"node {node.get('id')}"
        check_id("node", name, node)
        if node.get("type") not in nodes.KINDS or node.get("icon") not in ICONS:
            found.append(f"{name}: unknown type or icon")
            continue
        kind = nodes.kind(node)
        found += [f"{name}: {p}" for p in kind.problems(node)]
        for key, limit in (("x", width), ("y", height)):
            if not isinstance(node.get(key), int) or not 0 <= node[key] <= limit:
                found.append(f"{name}: {key} must be a whole number on the map (0 to {limit})")
        for key in kind.unique:
            if (kind.name, key, node.get(key)) in unique:
                found.append(f"{name}: another node already uses {key} {node.get(key)}")
            unique.add((kind.name, key, node.get(key)))
    return found


def dump(doc: dict) -> str:
    """The file's text: one line to a node, so that edits show well in a diff."""
    def record(r, skip):
        return ", ".join(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in r.items() if k != skip)

    out = []
    for event in doc["events"]:
        chapters = []
        for chapter in event["chapters"]:
            lines = ",\n".join("      " + json.dumps(n, ensure_ascii=False) for n in chapter["nodes"])
            chapters.append(f'    {{{record(chapter, "nodes")},\n     "nodes": [\n{lines}\n     ]}}')
        out.append(f'  {{{record(event, "chapters")},\n   "chapters": [\n' + ",\n".join(chapters) + "\n   ]}")
    return '{\n "events": [\n' + ",\n".join(out) + "\n ]\n}\n"


def save(doc: dict):
    """Write the file, if it can be used; otherwise ValueError with what is wrong."""
    if wrong := problems(doc):
        raise ValueError("\n".join(wrong))
    FILE.write_text(dump(doc))
    _cache.clear()
