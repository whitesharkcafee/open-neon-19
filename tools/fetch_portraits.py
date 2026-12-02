#!/usr/bin/env python3
"""Fetch player card pictures, which the content list we have does not include.

    tools/fetch_portraits.py [card id ...]
                (without ids: the starting squad's and the campaign map's cards)

A card that uses the dynamic face (elite and better, and event cards: see
gather_content.player_cards) asks for players_19_p<id>_AS; it gets p<id>_AS.png,
or the plain picture where the player has none. Other cards ask for
players_19_p<id> and get p<id>.png. The pictures are the released game's own,
still on EA's content server (prod/s/static); they are saved to work/portraits/
for gather_content.py to publish, and must never be committed.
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


def fetch(player: int, dynamic: bool):
    """(file name, PNG bytes) of the first suitable picture the site has, else None."""
    for variant in (("p{}_AS.png", "p{}.png") if dynamic else ("p{}.png",)):
        name = variant.format(player)
        request = urllib.request.Request(f"{BASE}/{name}", headers={"User-Agent": "Mozilla/5.0"})
        time.sleep(1)                       # one request a second
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                data = reply.read()
        except urllib.error.HTTPError as error:
            if error.code not in (403, 404):
                raise
            continue
        if data.startswith(b"\x89PNG"):
            return name, data
    return None


def main():
    ids = [int(a) for a in sys.argv[1:]]
    if not ids:
        import events
        import squad
        ids = [card for _, card, _ in squad.pick()] + [card for p in events.placements() for card in p.kind.cards(p.node)]
    folder = ROOT / "work" / "portraits"
    folder.mkdir(parents=True, exist_ok=True)
    database = gather_content.original.FILES / gather_content.original.entries()["proto_PLAYERS"][0]
    cards = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    wanted = {}                             # resource name: (player, dynamic)
    for card in ids:
        row = cards.execute("SELECT cardType, tags FROM playerCards WHERE id = ?", (card,)).fetchone()
        if not row:
            print(card, "no such card")
            continue
        dynamic = gather_content.dynamic_face(*row)
        player = card % 1000000             # card ids end in the player's
        wanted[f"players_19_p{player}" + ("_AS" if dynamic else "")] = (player, dynamic)
    for resource, (player, dynamic) in wanted.items():
        if found := fetch(player, dynamic):
            name, data = found
            Image.open(io.BytesIO(data)).convert("RGBA").save(folder / resource, "PNG")
            print(resource, "<-", name)
        else:
            print(resource, "no picture")


if __name__ == "__main__":
    main()
