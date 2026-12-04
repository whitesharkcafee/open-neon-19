#!/usr/bin/env python3
"""An editor for the events and their maps (content/events.json) and for the store
(content/store.json), in the web browser.

    tools/event_editor.py [--port 8020]      then open http://127.0.0.1:8020

Pick an event and a chapter (its map), drag the nodes on the map, change what each
one plays and pays, add or remove nodes, chapters and events. The form of a node is
made from what its kind asks for (server/nodes/), so a new kind needs nothing here.
Save writes content/events.json, which the running server reads at once.
Publish rebuilds the files the game downloads (listed rewards, energy, texts,
card pictures); restart the game afterwards. "Reset progress" makes a node
unwon again on the local account, to try its reward a second time.

The Store tab sets what the store sells: its categories and packs, their names,
pictures, prices (coins, FIFA Points or gems; two to choose from if wanted)
and players. The Levels tab sets what reaching each manager level gives
(content/levels.json). The News tab writes the news the game shows in a window
when there is something new (content/news.json); publish it for the game to get it.

It listens on this computer only.
"""
import argparse
import dataclasses
import functools
import json
import re
import sqlite3
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tools"))
import currencies  # noqa: E402
import events  # noqa: E402
import levels  # noqa: E402
import news  # noqa: E402
import nodes  # noqa: E402
import original  # noqa: E402
import packs  # noqa: E402
import rpc  # noqa: E402
import squad  # noqa: E402
import store  # noqa: E402
import users  # noqa: E402

PAGE = Path(__file__).with_name("event_editor.html")
PUBLISHED = ROOT / "server" / "content" / "13" / "res"


def original_file(name: str) -> Path:
    return original.FILES / original.entries()[name][0]


def players() -> list:
    """[(card id, name, rating, tradeable, kind)] of every card, from the original
    databases. A card tagged no_auction cannot be sold or traded."""
    names = {}
    db = sqlite3.connect(f"file:{PUBLISHED / 'db_PLAYER_BASE'}?mode=ro", uri=True)
    for ident, data in db.execute("SELECT id, data FROM players"):
        fields = dict(rpc.decode(data)[0])
        # 4 and 5 are the names a card shows; 2 and 3 first and last name.
        shown = fields.get(4) or b" ".join(v for v in (fields.get(2), fields.get(3)) if isinstance(v, bytes))
        names[ident] = shown.decode("utf-8", "replace") if isinstance(shown, bytes) else ""
    db.close()
    db = sqlite3.connect(f"file:{squad.mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    cards = [(card, names.get(card % 1000000, "?"), ovr, "no_auction" not in (tags or "").split("|"),
              store.kind_of(card_type, team))
             for card, ovr, card_type, team, tags in db.execute(
                 "SELECT id, ovr, cardType, teamId, tags FROM playerCards ORDER BY ovr DESC, id")
             if not squad.is_tier_id(card)]
    db.close()
    return cards


def search(cards: list, query: dict) -> list:
    """The cards matching a search: q (a name or card id), kind, trade, min and max."""
    asked = {key: values[0].strip() for key, values in query.items()}
    wanted, kind, trade = asked.get("q", "").casefold(), asked.get("kind"), asked.get("trade")
    low, high = (int(asked[k]) if asked.get(k, "").isdigit() else None for k in ("min", "max"))
    if wanted.isdigit():
        return [c for c in cards if str(c[0]) == wanted]
    if not (wanted or kind or trade or low or high):
        return []
    return [c for c in cards if wanted in c[1].casefold() and (not kind or c[4] == kind)
            and (not trade or trade == store.TRADE[not c[3]])
            and (low is None or c[2] >= low) and (high is None or c[2] <= high)]


def teams() -> list:
    """[(team id, name)] of every club and country that has players."""
    words = texts()
    db = sqlite3.connect(f"file:{PUBLISHED / 'db_PLAYER_BASE'}?mode=ro", uri=True)
    found = [(team, words[f"TeamName_{team}"])
             for team, in db.execute("SELECT DISTINCT teamId FROM playerCards") if f"TeamName_{team}" in words]
    db.close()
    return sorted(found, key=lambda t: t[1].casefold())


def texts() -> dict:
    """The game's English texts, without their colour tags."""
    db = sqlite3.connect(f"file:{PUBLISHED / 'db_EN_US'}?mode=ro", uri=True)
    found = {key: re.sub(r"<[^>]*>", "", value) for key, value in db.execute("SELECT id, data FROM db_EN_US")}
    db.close()
    return found


def items() -> list:
    """[(currency name, what it is)] of everything a pack can hold besides players."""
    wearers = {"ATTMAT": "attackers", "MIDMAT": "midfielders", "DEFMAT": "defenders", "GKMAT": "goalkeepers"}
    found = []
    for name, (_, worth, tags) in currencies.items().items():
        fits = [word for tag, word in wearers.items() if tag in tags]
        who = "any player" if len(fits) == len(wearers) else ", ".join(fits) or "any player"
        found.append((len(fits) != len(wearers), who, worth, name, f"Training XP {worth:,} ({who})"))
    return ([("COIN", "Coins"), ("CASH", "FIFA Points"), ("CASHGEM", "Gems"), ("XP", "Manager XP")]
            + [(name, label) for *_, name, label in sorted(found)])


def goals() -> list:
    """Every objective the original data has for a node to use. A season (liveevents
    row: 3 title, 7 weeks of {2 challenge: {2 scenario, 10 opponent team}}) holds
    challenges, each playing a scenario (scenarios row: 2 objective), the goal shown."""
    words = texts()

    def said(key):
        key = key.decode() if isinstance(key, bytes) else ""
        return words.get(key) or key

    db = sqlite3.connect(f"file:{original_file('proto_SEASONS')}?mode=ro", uri=True)
    objectives = {ident: dict(rpc.decode(data)[0]).get(2)
                  for ident, data in db.execute("SELECT id, data FROM scenarios")}
    found, seen = [], set()
    for season, data in db.execute("SELECT id, data FROM liveevents"):
        fields = rpc.decode(data)[0]
        for week in (value for n, value in fields if n == 7):
            for challenge in (dict(v) for k, v in week if k == 2):
                scenario = challenge.get(2)
                if season <= 0 or not isinstance(scenario, int) or (season, scenario) in seen:
                    continue
                seen.add((season, scenario))
                key = objectives.get(scenario)
                title = dict(fields).get(3)
                # The drills an objective was written for, going by its keys' names.
                names = f"{key} {title}".lower()
                drills = [f"tutorial_{d}ing" for d in ("shoot", "pass", "dribbl", "defend") if d in names]
                found.append({"season": season, "scenario": scenario, "goal": said(key), "title": said(title),
                              "match": key == b"objective_winmatch",
                              "opponent": challenge.get(10), "drills": drills})
    db.close()
    return sorted(found, key=lambda g: (g["season"] != 9000, g["title"], g["season"]))


def kinds() -> list:
    """The kinds of node, with the settings each asks for."""
    return [{"name": k.name, "label": k.label, "icon": k.icon, "titled": k.titled,
             "fields": [dataclasses.asdict(f) for f in k.fields]} for k in nodes.KINDS.values()]


def choices() -> dict:
    """What the page offers: the kinds of node, the drills, the objectives they can have, and so on."""
    drills = sorted(name.removeprefix("v1_skillgames_").lower() for name in original.entries()
                    if re.fullmatch(r"v1_skillgames_TUTORIAL_[A-Z0-9_]+", name))
    return {"kinds": kinds(), "drills": drills, "goals": goals(), "icons": events.ICONS,
            "packs": list(packs.PACKS), "tile": events.TILE,
            "art": store.ART, "tiles": store.TILES, "currencies": store.CURRENCIES, "first_offer": store.FIRST_ID,
            "news_pictures": news.PICTURES, "news_layouts": news.LAYOUTS,
            "news_opens": {key: label for key, (label, _) in news.OPENS.items()},
            "player_kinds": store.KINDS, "pool": store.POOL_SIZE, "max_pool": store.MAX_POOL,
            "level_table": [(level, xp, levels.energy_cap(level)) for level, xp, _ in levels.table()]}


@functools.lru_cache(maxsize=None)
def originals() -> dict:
    """original.entries(), kept: listing the mirror takes seconds."""
    return original.entries()


def art_file(name: str):
    """A pack picture: the published file, else the original one."""
    if (published := PUBLISHED / name).is_file():
        return published
    return original.FILES / originals()[name][0] if name in originals() else None


def save(body: dict):
    """Write the files, or none if one of them cannot be used."""
    if wrong := events.problems(body["doc"]) + store.problems(body["store"]) + levels.problems(body["levels"])\
            + news.problems(body["news"]):
        raise ValueError("\n".join(wrong))
    events.save(body["doc"])
    store.save(body["store"])
    levels.save(body["levels"])
    news.save(body["news"])


progress = {"text": ""}         # what publishing is doing, for the page to show


def run(step: str, script: str, *args):
    """Run a tool, keeping its latest line in `progress`; (exit code, output)."""
    progress["text"] = step
    process = subprocess.Popen([sys.executable, "-u", ROOT / "tools" / script, *args], cwd=ROOT,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    for line in process.stdout:
        lines.append(line)
        progress["text"] = f"{step}\n{line.strip()[:200]}"
    return process.wait(), "".join(lines).strip()[-1500:]


def publish() -> str:
    """Card pictures for the cards on the maps and in the store's packs, then the
    files the game downloads. Says what happened; pictures that could not be
    fetched do not stop the publishing."""
    # Pictures already kept are not fetched again.
    failed, pictures = run("1 of 2: fetching new player pictures", "fetch_portraits.py")
    broken, files = run("2 of 2: building the game's files", "gather_content.py", "--game", "13")
    progress["text"] = ""
    if broken:
        raise RuntimeError(files)
    if failed:
        return "Published, but player pictures could not be fetched:\n" + pictures
    return (pictures + "\n" if pictures else "") + "Published."


def reset(ident: int):
    """Make a node unwon again, and take back what it gave."""
    if placed := events.find(ident):
        placed.kind.reset(placed.node)
    users.forget(ident)


class Editor(BaseHTTPRequestHandler):
    cache = {}

    def send(self, body, kind="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def local(self) -> bool:
        """Refuse other web pages: only this computer's name, and our own origin."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or urlsplit(origin).netloc in hosts)

    def cached(self, name, make):
        if name not in self.cache:
            self.cache[name] = make()
        return self.cache[name]

    def do_GET(self):
        if not self.local():
            return self.send({"error": "local use only"}, status=403)
        url = urlsplit(self.path)
        if url.path == "/":
            return self.send(PAGE.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/state":
            return self.send({"doc": events.load(), "store": store.load(), "levels": levels.load(),
                              "news": news.load(),
                              "won": sorted(users.won()),
                              **self.cached("choices", choices)})
        if url.path == "/progress":
            return self.send(progress)
        if url.path == "/teams":
            return self.send(self.cached("teams", teams))
        if url.path == "/items":
            return self.send(self.cached("items", items))
        if (picture := re.fullmatch(r"/art/(\w+)", url.path)) and picture[1] in {*store.ART, *store.TILES, *news.PICTURES}:
            if image := art_file(picture[1]):
                return self.send(image.read_bytes(), "image/png")
        if url.path == "/players":
            found = search(self.cached("players", players), parse_qs(url.query))
            return self.send({"total": len(found), "cards": found[:80]})
        if tile := re.fullmatch(r"/map/(\w+?)(\d+)", url.path):      # a map's name, then the tile's number
            image = PUBLISHED / (tile[1] + tile[2])
            if image.is_file():
                return self.send(image.read_bytes(), "image/png")
        self.send({"error": "not found"}, status=404)

    def do_POST(self):
        if not self.local() or self.headers.get("Content-Type") != "application/json":
            return self.send({"error": "local use only"}, status=403)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if self.path == "/save":
                try:
                    save(body)
                except ValueError as wrong:
                    return self.send({"error": str(wrong)}, status=400)
                return self.send({"message": "Saved."})
            if self.path == "/pool":     # the players a pack as edited can give
                offer = body["offer"]
                if wrong := store._player_problems(offer):
                    return self.send({"error": "; ".join(wrong)}, status=400)
                cards = {c[0]: c for c in self.cached("players", players)}
                return self.send({"fitting": len(store.fitting(offer)) if offer["players"] == "filter" else None,
                                  "cards": [cards[c] for c in store.pool(offer) if c in cards]})
            if self.path == "/publish":
                return self.send({"message": publish() + "\nFully close and reopen the game."})
            if self.path == "/reset":
                reset(int(body["id"]))
                return self.send({"message": f"Node {int(body['id'])} is unwon again."})
        except Exception as error:      # shown in the page
            return self.send({"error": str(error)}, status=500)
        self.send({"error": "not found"}, status=404)

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8020)
    port = parser.parse_args().port
    print(f"Event editor: http://127.0.0.1:{port}  (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Editor).serve_forever()


if __name__ == "__main__":
    main()
