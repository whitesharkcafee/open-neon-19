"""The manager's levels: the XP each takes and what reaching it gives.

The XP thresholds and the growth of the energy cap are the released game's
(xml_XP_LEVEL_CONFIG), which the client reads too: its XP bar is drawn from them.
What a level gives was the original server's business, so it is ours:
content/levels.json (tools/event_editor.py edits it):

    {"every": [...],              what a level gives unless it has a list of its own
     "levels": {"5": [...]}}      level number: its own list (empty: nothing)

A list holds what a pack node's contents do (nodes/pack.py), except manager XP:
{"card": <card id>} or {"item": <currency name>, "amount": <n>}.
"""
import functools
import json
import re
from pathlib import Path

import currencies
import squad

FILE = Path(__file__).resolve().parent.parent / "content" / "levels.json"
BALANCES = ("COIN", "CASH", "CASHGEM")      # besides the items (currencies.items)
# The cap of a new manager, as screenshots of the released game show it. The 2018
# table starts at 80; its growth from level to level is added to this.
FIRST_CAP = 60


@functools.lru_cache(maxsize=None)
def _parsed(path: Path) -> list:
    found = []
    for attributes in re.findall(r"<level\s([^>]*)/>", path.read_text(errors="replace")):
        values = dict(re.findall(r'(\w+)="([^"]*)"', attributes))
        found.append((int(values["id"]), int(values["xp"]), int(values["staminaCap"])))
    return sorted(found)


def table() -> list:
    """[(level, total XP it takes, energy cap of the 2018 table)], if mirrored."""
    return _parsed(squad.mirrored("xml_XP_LEVEL_CONFIG")) if squad.available() else []


def level_for(xp: int) -> int:
    """The level a manager with this much XP has reached."""
    return max((level for level, needed, _ in table() if needed <= xp), default=1)


def energy_cap(level: int) -> int:
    caps = {number: cap for number, _, cap in table()}
    return FIRST_CAP + caps[level] - caps[1] if level in caps else FIRST_CAP


_cache = {}


def load() -> dict:
    stat = FILE.stat()
    key = (FILE, stat.st_mtime_ns, stat.st_size)
    if _cache.get("key") != key:
        _cache.update(key=key, doc=json.loads(FILE.read_text()))
    return _cache["doc"]


def contents(level: int) -> list:
    """What reaching a level gives, as the file lists it."""
    doc = load()
    return doc["levels"].get(str(level), doc["every"])


def rewards(first: int, last: int):
    """({currency name: amount}, [card]) the levels first to last give together."""
    amounts, cards = {}, []
    for level in range(first, last + 1):
        for entry in contents(level):
            if "card" in entry:
                cards.append(entry["card"])
            else:
                amounts[entry["item"]] = amounts.get(entry["item"], 0) + entry["amount"]
    return amounts, cards


def cards() -> list:
    """Every player card a level can give (their pictures are needed)."""
    doc = load()
    return list(dict.fromkeys(e["card"] for listed in (doc["every"], *doc["levels"].values())
                              for e in listed if "card" in e))


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _list_problems(entries) -> list:
    if not isinstance(entries, list):
        return ["its rewards must be a list"]
    known = set(currencies.items()) | set(BALANCES) if squad.available() else None
    found, seen = [], set()
    for entry in entries:
        keys = set(entry) if isinstance(entry, dict) else set()
        if keys not in ({"card"}, {"item", "amount"}):
            found.append("each reward is a card, or an item and its amount")
            continue
        if not _whole(entry.get("card", entry.get("amount"))):
            found.append("card ids and amounts must be whole numbers above zero")
        item = entry.get("item")
        if item == "XP":
            found.append("a level cannot give manager XP")
        elif item is not None and known is not None and item not in known:
            found.append(f"unknown item {item}")
        what = entry.get("card", item)
        if what in seen:
            found.append(f"{what} is listed twice")
        seen.add(what)
    return found


def problems(doc: dict) -> list:
    """What is wrong with the contents of the file, in words (nothing if it can be used)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("levels"), dict) or "every" not in doc:
        return ["the levels file needs \"every\" and \"levels\""]
    found = [f"every level: {p}" for p in _list_problems(doc["every"])]
    numbers = {level for level, _, _ in table()}
    for key, entries in doc["levels"].items():
        if not key.isdigit() or str(int(key)) != key or int(key) < 2 or (numbers and int(key) not in numbers):
            found.append(f"level {key}: there is no such level to reach")
        found += [f"level {key}: {p}" for p in _list_problems(entries)]
    return found


def dump(doc: dict) -> str:
    """The file's text: one line to a level, so that edits show well in a diff."""
    lines = ",\n".join(f"  {json.dumps(key)}: {json.dumps(doc['levels'][key])}"
                       for key in sorted(doc["levels"], key=int))
    return (f'{{\n "every": {json.dumps(doc["every"])},\n "levels": {{'
            + (f"\n{lines}\n " if lines else "") + "}\n}\n")


def save(doc: dict):
    """Write the file, if it can be used; otherwise ValueError with what is wrong."""
    if wrong := problems(doc):
        raise ValueError("\n".join(wrong))
    FILE.write_text(dump(doc))
    _cache.clear()
