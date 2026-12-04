#!/usr/bin/env python3
"""Fetch player card pictures, which the content list we have does not include.

    tools/fetch_portraits.py [--icons] [card id ...]
                (without ids: the starting squad's, the manager's, the campaign map's and the
                store packs' cards; --icons: every Icon's)

A card that uses the dynamic face (elite and better, and event cards: see
gather_content.player_cards) asks for players_19_p<id>_AS; it gets p<id>_AS.png,
or the plain picture where the player has none. Other cards ask for
players_19_p<id> and get p<id>.png. An Icon also gets its whole card picture, p<id>_ICON1.png (elite)
or p<id>_ICON2.png (master), as players_19_p<id>_ICON1 or _ICON2; where the site has
none under its number, the one under another number of the same Icon (the beta
counts Pele as 237067, the released game as 190043). The pictures are the released game's own,
still on EA's content server (prod/s/static); they are saved to work/portraits/
for gather_content.py to publish, and must never be committed. Pictures the site
does not have are listed in work/portraits_absent.txt and not asked for again,
unless their cards are named on the command line.
"""
import io
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://eaassets-a.akamaihd.net/fifa/u/f/fm19/prod/s/static/players/players_19"
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools"))
import gather_content  # noqa: E402
import rpc  # noqa: E402


class Unreachable(Exception):
    """The site did not say whether it has a picture."""


def fetch(variants):
    """(file name, PNG bytes) of the first suitable picture the site has, None if it
    has none of them."""
    failed = False
    for name in variants:
        request = urllib.request.Request(f"{BASE}/{name}", headers={"User-Agent": "Mozilla/5.0"})
        time.sleep(1)                       # one request a second
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                data = reply.read()
        except urllib.error.HTTPError as error:
            if error.code not in (403, 404):
                raise
            continue
        except (TimeoutError, urllib.error.URLError) as error:
            print(name, "not fetched:", error)
            failed = True
            continue
        if data.startswith(b"\x89PNG"):
            return name, data
    if failed:
        raise Unreachable
    return None


def numbers(cards, player: int) -> list:
    """An Icon's player numbers: this one, then the others under the same name."""
    names = {}
    icons = {card % 1000000 for (card,) in cards.execute("SELECT id FROM playerCards WHERE teamId = ?",
                                                         (gather_content.ICONS,))}
    for number, data in cards.execute("SELECT id, data FROM players"):
        fields = dict(rpc.decode(data)[0])
        names[number] = (fields.get(2), fields.get(3))      # first and last name
    return [player] + sorted(n for n in icons - {player} if names.get(n) == names[player])


def main():
    every_icon = "--icons" in sys.argv[1:]
    ids = [int(a) for a in sys.argv[1:] if a != "--icons"]
    named = bool(ids)
    if not ids and not every_icon:
        import events
        import levels
        import market
        import squad
        import store
        import users
        ids = [card for _, card, _ in squad.pick()] + [card for p in events.placements() for card in p.kind.cards(p.node)]
        ids += users.cards()
        ids += [card for offer in store.offers() for card in store.pool(offer.record)]
        ids += levels.cards() + market.pool()
    folder = ROOT / "work" / "portraits"
    folder.mkdir(parents=True, exist_ok=True)
    database = gather_content.original.FILES / gather_content.original.entries()["proto_PLAYERS"][0]
    cards = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    if every_icon:
        ids += [card for card, in cards.execute("SELECT id FROM playerCards WHERE teamId = ?",
                                                (gather_content.ICONS,))]
    wanted = {}                             # resource name: file names on the site, best first
    for card in ids:
        row = cards.execute("SELECT cardType, tags, teamId, ovr FROM playerCards WHERE id = ?", (card,)).fetchone()
        if not row:
            print(card, "no such card")
            continue
        kind, tags, team, rating = row
        dynamic = gather_content.dynamic_face(kind, tags)
        player = card % 1000000             # card ids end in the player's
        wanted[f"players_19_p{player}" + ("_AS" if dynamic else "")] = (
            (f"p{player}_AS.png", f"p{player}.png") if dynamic else (f"p{player}.png",))
        # An elite card can be trained into a master, with a master's picture.
        ratings = {rating} | ({gather_content.MASTER_RATING} if kind == gather_content.ELITE else set())
        for icon in {gather_content.icon_art(team, r) for r in ratings} - {None}:
            wanted[f"players_19_p{player}_{icon}"] = tuple(f"p{n}_{icon}.png" for n in numbers(cards, player))
    absent = folder.parent / "portraits_absent.txt"
    lacking = set(absent.read_text().split()) if absent.is_file() and not named else set()
    missing = [(resource, variants) for resource, variants in wanted.items()
               if resource not in lacking and not (folder / resource).is_file()]
    for number, (resource, variants) in enumerate(missing, 1):
        step = f"[{number}/{len(missing)}] {resource}"
        try:
            found = fetch(variants)
        except Unreachable:
            continue
        if found:
            name, data = found
            Image.open(io.BytesIO(data)).convert("RGBA").save(folder / resource, "PNG")
            print(step, "<-", name)
        else:
            with absent.open("a") as file:
                file.write(resource + "\n")
            print(step, "no picture")


if __name__ == "__main__":
    main()
