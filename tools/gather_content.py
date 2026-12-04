#!/usr/bin/env python3
"""Collect a file for every resource name the client has asked for, then publish.

Reads resource names from a --trace log, adds them to work/content/names.txt, and
resolves each one, first match wins:
    1. work/content/custom/<name>      files written by hand (recreated content)
       (content/ holds additions merged into donor files)
    2. the APK                         bootstrap text, splash config and images
    3. ref27/                          a newer game's downloaded cache, by name
    4. a generated placeholder         blank image / empty character map
Player card pictures also come from work/portraits/.
Unresolved names are listed and left out of the manifest. Everything stays under
work/content/<game>/ and server/content/<game>/, which git ignores.
"""
import colorsys
import io
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tarfile
import zipfile
import zlib
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import build_apk
import draw_ui
import drill_scripts
import look19
import ebig
import lua_patch
import original

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
import club
import events
import levels
import market
import news
import packs
import squad
import store
import rpc  # noqa: E402  (the server's protobuf encoding)
from nodes.base import Card, Currency

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "work" / "content"
SUFFIX = re.compile(r"_(S3TC|ETC1|ETC2|ATC|PVRTC)$")
BUNDLED = "assets/Data/DynamicAssets/android/"
GAMES = {  # major version: APK, engine inside it, the loading screen layout it asks for
    12: (ROOT / "apk" / "original.apk", "lib/armeabi-v7a/libFIFAMobileNeon.so", "splash19_v2.xml"),
    13: (ROOT / "apk" / "13" / "original.apk", "lib/arm64-v8a/libFIFAMobileNeon.so", "splash20.xml"),
}
GAME = 13                       # set by main()
# Original files published under a second name: a manager without a club (team 0)
# wears the game's own badge, and 13.0 renamed the My Team tile's backdrop.
STAND_INS = {"team_logos_256x256_L0": "team_logos_256x256_L130000", "mainmenu_MYTEAM_DEFAULT": "mainmenu_MYTEAM_BG",
             # The small package the engine starts with: the full one holds all it needs,
             # the cutscene scripts among it.
             "v1_fifagen3_COMMON_TINY": "v1_fifagen3_COMMON"}

NEWER_NAMES = (
    (r"(body_JERSEY_\d+_\d+_\d+_\d+_\d+_\d+)_0_(\w+)", r"\1_\2"),      # a seventh field
    (r"kit_KITWEAVE_NORMAL_(\w+)", r"kit_KITWEAVE_\1"),
    (r"kit_KIT_6004_\d+_0_(\w+)", r"kit_KIT_242_0_0_\1"),                # the opposing side's kit
    (r"shoe_SHOE_\d+_0_TEXTURES_(\w+)", r"shoe_SHOE_0_0_TEXTURES_\1"),
    (r"charactercmn_CHARACTERCMN_\d+_0_(\w+)", r"charactercmn_CHARACTERCMN_0_\1"),   # the shared skin data
    (r"ball_BALL_-1_(\w+)", r"ball_BALL_0_\1"),
)


def png(width, height, rgba, border=None):
    """A flat RGBA image, optionally with a one pixel frame."""
    edge = bytes(border or rgba)
    inner = edge + bytes(rgba) * (width - 2) + edge
    raw = b"".join(b"\0" + (edge * width if y in (0, height - 1) else inner) for y in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def apk_sources():
    """{resource name: bytes} for what the APK itself can name."""
    apk, _, layout = GAMES[GAME]
    out = {}
    with zipfile.ZipFile(apk) as z:
        files = {n[len(BUNDLED):]: n for n in z.namelist() if n.startswith(BUNDLED)}
        for short, full in files.items():
            if short.startswith("lang_BOOTSTRAP_"):
                out[short.removesuffix(".properties")] = z.read(full)
        splash = z.read(files[layout])
        out["xml_SPLASH_SCREEN_CONFIG_V2" if GAME == 12 else "xml_SPLASH_SCREEN_CONFIG"] = splash
        out["db_EN_US"] = language_database(out["lang_BOOTSTRAP_EN_US"])
        for tag in re.findall(r"<resource [^>]*/>", splash.decode()):
            attributes = dict(re.findall(r'(\w+)="([^"]*)"', tag))
            if attributes.get("value") in files:
                out[attributes["name"]] = z.read(files[attributes["value"]])
    if GAME == 13:
        out.update({name: data for name, (_, data) in look19.images().items()})  # 19's art
    # Only the smaller of each backdrop pair ships; use it for the larger too.
    for name in [n for n in out if n.endswith("_1024")]:
        out.setdefault(name.removesuffix("1024") + "2048", out[name])
    if "bgloginflow_BACKGROUND_2048" in out:
        out.setdefault("bgloginflow_BACKGROUND_V2_2048", out["bgloginflow_BACKGROUND_2048"])
    return out


# Files bundled with the newer game (FC Mobile 28.0.01) under random names,
# identified by what they contain.
DONOR_BUNDLED = {
    "base.apk": ("assets/Data/DynamicAssets/android/", {
        "v6_fifagen3_SETPLAYSREACTION_PKG": "7famOpfHw3",
        "v6_fifagen3_UCC_PKG": "7tLkl28rUY",
        "v6_fifagen3_COMMON": "BKns0P84KC",         # rigs; also used for COMMON_TINY
        "v6_fifagen3_COMMON_TINY": "BKns0P84KC",
        "v6_fifagen3_PHYSICS_PKG": "CUaAqYH4Bz",
        "v6_fifagen3_TACKLESCOLLISION_PKG": "CYrK2XMY3H",
        "v6_fifagen3_USEDINGAME": "EOOU6IwnZX",     # least certain
        "v6_fifagen3_DRIBBLING_PKG": "EUlWEsg8fU",
        "v6_fifagen3_CROWD_PKG": "g7DL238WWf",
        "v6_fifagen3_LOCOMOTION_PKG": "iEHoIWfEvr",
        "v6_fifagen3_SHOTSPASSESHEADERS_PKG": "o8ck4Qdt7K",
        "v6_fifagen3_TRAPPING_PKG": "ta686Hnn56",
        "v6_fifagen3_KEEPER_PKG": "y12DPUswOF",
    }),
    "split_AssetPack1.apk": ("assets/install-time-assets/", {
        "fifagen3_LUA": "AbFy6k9HsQ",
        "fifagen3_SHADERS": "l1YfTvvne4",
    }),
}


def properties(data: bytes) -> dict:
    return {key: value.replace("\\n", "\n").strip()
            for key, value in (line.split("=", 1) for line in data.decode("utf-8-sig").splitlines()
                               if "=" in line and not line.startswith("#"))}


def language_database(bootstrap: bytes) -> bytes:
    """The client runs "SELECT data FROM db_<LOCALE> WHERE id = ?".
    Later sources win: a newer game's bootstrap strings, our own (content/),
    then the strings the 2019 APK ships. Other keys are simply absent."""
    strings = {}
    donor = ROOT / "ref27" / "base.apk"
    if donor.is_file():
        with zipfile.ZipFile(donor) as z:
            strings.update(properties(z.read(BUNDLED + "lang_BOOTSTRAP_EN_US.properties")))
    strings.update(properties((ROOT / "content" / "strings_EN_US.properties").read_bytes()))
    strings.update(properties(bootstrap))
    strings.update(events.strings())        # texts written for an event, a map or a node
    strings.update(store.strings())         # and for the store
    strings.update(news.strings())          # and the news
    rows = list(strings.items())
    # FM19_PROBE_TEXT=<strings dump>: every other key-like string displays as
    # itself, to find out which keys a screen asks for.
    if probe := os.environ.get("FM19_PROBE_TEXT"):
        rows += [(k, k) for k in set(Path(probe).read_text(errors="replace").split("\n"))
                 if k not in strings and re.fullmatch(r"[A-Za-z]\w*_\w+", k)]
    path = WORK / "language.db"
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE db_EN_US (id TEXT PRIMARY KEY, data TEXT NOT NULL)')
    db.executemany('INSERT OR REPLACE INTO db_EN_US VALUES (?, ?)', rows)
    db.commit()
    db.close()
    return path.read_bytes()


def add_strings(database: Path, extra: bytes) -> bytes:
    """The original language database, plus keys it does not have (the 2019 APK
    is six months newer than the mirrored content, and a few strings are ours)."""
    path = WORK / "language_merged.db"
    shutil.copyfile(database, path)
    (WORK / "language_extra.db").write_bytes(extra)
    db = sqlite3.connect(path)
    db.execute("ATTACH DATABASE ? AS extra", (str(WORK / "language_extra.db"),))
    db.execute("INSERT INTO db_EN_US (id, data) SELECT id, data FROM extra.db_EN_US "
               "WHERE id NOT IN (SELECT id FROM db_EN_US)")
    db.commit()
    db.close()
    return path.read_bytes()


# The mirrored menu layout is the beta's, which hides VIP and locks most tiles "during
# beta". Edits that give the released game's menu: (text in the file, replacement).
RETAIL_MENU = [
    (rb'<eval phase="after" expression="#sidebar\._vipButton\.visible = false"/>', rb""),
    (rb'<eval phase="after" expression="#sidebar\._buttons\.remove\(#sidebar\._vipButton\)"/>', rb""),
    *((rb"(#%s\.lockedReason = )'beta_\w+'" % tile.encode(), rb"\1'%s'" % reason.encode()) for tile, reason in (
        ("sasTile", "openneon_lock_sas"), ("liveeventTile", "openneon_lock_liveevent"),
        ("leagueTile", "openneon_lock_league"), ("rtSasTile", "openneon_lock_h2h"),
        ("storeTile", "mainmenu_store_lockedreason"), ("myTeamTile", "mainmenu_myteam_lockedreason"),
        ("objectivesButton", "mainmenu_objectives_lockedreason"))),
]


def retail_menu(data: bytes) -> bytes:
    for pattern, replacement in RETAIL_MENU:
        data, count = re.subn(pattern, replacement, data)
        if not count:
            raise SystemExit(f"mainmenu_MAINMENU: nothing matches {pattern.decode()}")
    return data


LOCALISED = re.compile(r"_EN(_US)?$")


def encode(fields) -> bytes:
    """The reverse of rpc.decode."""
    return b"".join(rpc.group(n, encode(v)) if isinstance(v, list) else
                    rpc.blob(n, v) if isinstance(v, bytes) else rpc.integer(n, v) for n, v in fields)


def hub_config(data: bytes) -> bytes:
    """proto_HUB_CONFIG lists the menu's changing tiles: repeated entries (1) of
    {1 tile, 2 shown from, 3 until, 4 image, 5 title, 9 conditions, 11 campaign a tap
    opens, ...}. The mirrored dates ran out in January 2020, which leaves a tile
    empty, so the centre tile and the unlocked store's get entries that last: the
    featured event's picture (for Kick-Off, the one a new manager saw) and the
    store's (store_tiles). Both titles are part of the pictures."""
    event = events.featured()
    lasting = {tile: [(1, tile), (2, 0), (3, 2**31 - 1), (4, image), (5, b""), (8, 0), (11, opens)]
               for tile, image, opens in ((b"singlecampaign", event["tile"].encode(), event["name"].encode()),
                                          (b"store", b"mainmenu_STORE", b""))}
    entries = rpc.decode(data)[0]
    if missing := lasting.keys() - {dict(entry).get(1) for _, entry in entries}:
        raise SystemExit(f"proto_HUB_CONFIG: no {b', '.join(missing).decode()} tile")
    return encode([(n, lasting.get(dict(entry).get(1), entry)) for n, entry in entries])


# What the map's nodes pay is content/events.json (server/events.py). Each node with a
# reward has an entry in the rewards database, which its panel lists.
def preview_item(reward) -> list:
    """PreviewItem {1 card, 2 name, 3 type (2 player, 3 currency), 4 amount}."""
    if isinstance(reward, Currency):
        return [(2, reward.name.encode()), (3, 3), (4, reward.amount)]
    if isinstance(reward, Card):
        return [(1, reward.card), (3, 2), (4, 1)]
    raise TypeError(f"no preview for {reward!r}")


def previews() -> dict:
    """{entry id: [(item fields)]}, the items also having 6 guaranteed and 7 tag."""
    found = {}
    for placed in events.placements():
        if rewards := placed.kind.rewards(placed.node):
            found[events.PREVIEWS + placed.id] = [preview_item(r) + [(6, 1), (7, b"GUARANTEED"), (16, 0)]
                                                  for r in rewards]
    for offer in store.offers():    # what a pack in the store may hold
        if "proto_PLAYERS" in original.entries():
            found[offer.id] = [preview_item(Card(card)) + [(6, 0), (7, b""), (16, 0)]
                               for card in store.pool(offer.record)]
            found[offer.id] += [preview_item(Currency(name, amount)) + [(6, 1), (7, b"GUARANTEED"), (16, 0)]
                                for name, amount in offer.amounts.items()]
    return found


def rewards_preview(data: bytes) -> bytes:
    """The same entries in xml_REWARDS_PREVIEW, which 12.4 reads (currencies only)."""
    entries = ""
    for ident, items in previews().items():
        listed = "".join(f'<previewItem type="PACKITEM_CURRENCY" itemName="{dict(i)[2].decode()}" '
                         f'amountValueMin="{dict(i)[4]}" guaranteed="true"/>' for i in items if 2 in dict(i))
        entries += f'<preview id="{ident}">{listed}</preview>'
    out = data.replace(b"<rewardpreviews>", f"<rewardpreviews>{entries}".encode(), 1)
    if out == data:
        raise SystemExit("xml_REWARDS_PREVIEW: no preview list")
    return out


def rewards_database() -> bytes:
    """db_REWARDS_PREVIEW, where 13.0 looks an entry up (SELECT data FROM
    rewardsPreview WHERE id = ?): RewardPreview {1 id, 2 item, 5 1}, as the newer
    game's."""
    empty = game_database()
    path = WORK / "rewards.db"
    path.write_bytes(empty)
    db = sqlite3.connect(path)
    for ident, items in previews().items():
        db.execute("INSERT INTO rewardsPreview VALUES (?, ?)",
                   (ident, encode([(1, ident), *((2, item) for item in items), (5, 1), (6, 0), (7, 0)])))
    db.commit()
    db.close()
    return path.read_bytes()


def logo_config(data: bytes) -> bytes:
    """xml_USER_LOGOS_CONFIG, naming pictures the released content holds."""
    return club.logos(data.decode("utf-8", "replace"), original.entries().keys())[0].encode()


def used_packs() -> list:
    """The packs (server/packs.py) the events' rewards come in and the store sells."""
    keys = {event["pack"] for event in events.listed()}
    return [packs.get(key) for key in sorted(keys)] + [packs.LEVEL] + [offer.pack for offer in store.offers()]


def store_art() -> set:
    """The crests and flags of the cards the store's packs and the nodes hold."""
    if "proto_PLAYERS" not in original.entries():
        return set()
    cards = {card for offer in store.offers() for card in store.pool(offer.record)} | set(levels.cards())
    cards |= set(market.pool())
    cards |= {card for placed in events.placements() for card in placed.kind.cards(placed.node)}
    db = sqlite3.connect(original.FILES / original.entries()["proto_PLAYERS"][0])
    names = set()
    for card, team, nation in db.execute("SELECT id, teamId, nationality FROM playerCards"):
        if card in cards:
            names |= {f"team_logos_{size}_L{team}" for size in ("32x32", "64x64", "256x256")}
            names |= {f"flags_{size}_F_{nation}" for size in ("32x32", "64x64", "128x128")}
    db.close()
    return names & original.entries().keys()


def cardpacks_database() -> bytes:
    """db_CARDPACKS_TEXT_CONFIG, where 13.0 looks a pack up: CardPackText {1 id,
    2 name, 3 title, 4 image, 5 colour, 6 skip the opening popup}, as the engine's
    parser reads it (the newer game swaps the first two, and crashes this one)."""
    empty = game_database()
    path = WORK / "cardpacks.db"
    path.write_bytes(empty)
    db = sqlite3.connect(path)
    for pack in used_packs():
        record = [(1, pack.id), (2, pack.name.encode()), (3, pack.title.encode()), (4, pack.image.encode()),
                  (5, pack.colour), (6, 0)]
        db.execute("INSERT INTO cardpacks_text VALUES (?, ?)", (pack.id, encode(record)))
    db.commit()
    db.close()
    return path.read_bytes()


# The store's menu tile is the only one without a heading: it is written onto its
# picture, where and as large as the client writes the other tiles'.
STORE_TILES = {"mainmenu_STORE": (255, 255, 255), "mainmenu_STOREPANEL_LOCKED": (125, 140, 150)}


def store_tiles() -> dict:
    """{resource name: PNG} of the store tile's pictures with STORE on them, in the
    font of the APK."""
    apk = GAMES[12][0]
    if not apk.is_file() or not STORE_TILES.keys() <= original.entries().keys():
        return {}
    with zipfile.ZipFile(apk) as z:
        font = ImageFont.truetype(io.BytesIO(z.read("assets/Posterama-Bold.ttf")), 23)
    found = {}
    for name, colour in STORE_TILES.items():
        picture = Image.open(original.FILES / original.entries()[name][0]).convert("RGBA")
        ImageDraw.Draw(picture).text((16, 21), "STORE", font=font, fill=colour, anchor="lm")
        out = io.BytesIO()
        picture.save(out, "PNG")
        found[name] = out.getvalue()
    return found


def start_flows(data: bytes) -> bytes:
    """What shows as a match starts. The skill games' flow (3) opened on the contest of
    strength, which drills do without: leave it a short wait. An empty flow never ends,
    and the controls stay hidden. The campaign's flow (4), its matches', is left with
    both lineups."""
    out, count = re.subn(rb'(<matchStartOverlayFlow id="3"[^>]*>).*?(\s*</matchStartOverlayFlow>)',
                         rb'\1<Wait duration="1"/>\2', data, flags=re.S)
    if count != 1:
        raise SystemExit("match start flow 3 not found")
    return out


def write_scenario(db, template: int, start):
    """A match node's own scenario, made from a released one: ScenarioDef {1 id,
    3 awayScore, 4 homeScore, 5 half, 6 timeRemaining}."""
    data = db.execute("SELECT data FROM scenarios WHERE id = ?", (template,)).fetchone()[0]
    changes = {1: start.scenario, 3: start.away_score, 4: start.home_score,
               5: (b"HALF_FIRST", b"HALF_SECOND")[start.half], 6: start.minutes}
    fields = rpc.decode(data)[0]
    record = [(n, changes.get(n, v)) for n, v in fields]
    record += [(n, v) for n, v in changes.items() if n not in dict(fields)]
    db.execute("INSERT OR REPLACE INTO scenarios (id, data) VALUES (?, ?)",
               (start.scenario, encode(sorted(record, key=lambda f: f[0]))))


def seasons(source: Path) -> bytes:
    """proto_SEASONS: table liveevents, one season per row, {1 id, 7 {1 key,
    2 ChallengeDef {2 scenario, 5 description, 7 energy cost, 8 reward, 9 first-win
    reward {1 preview entry, 2 preview name, 3 coins, 4 xp, 9 pack}}}}. The mirrored
    data predates the released game's numbers, so each drill node sets its own."""
    path = WORK / "seasons.db"
    path.write_bytes(source.read_bytes())
    db = sqlite3.connect(path)
    for placed in events.placements():
        node, spec = placed.node, placed.kind.season_spec(placed.node)
        if spec is None:
            continue
        prize = {1: events.PREVIEWS + node["id"], 2: b"", 3: spec.coins, 4: spec.xp, 9: 0}
        changes = {7: spec.energy}
        if description := events.text_key("node", node, "description"):
            changes[5] = description.encode()
        if start := spec.start:
            # ChallengeDef 10 opponentTeam, 11 opponentRating, 15 userPlayingAtHome
            changes |= {2: start.scenario, 10: start.opponent, 11: start.rating, 15: 1}
            write_scenario(db, spec.scenario, start)
        found = []

        def challenge(fields):
            out = []
            for number, value in fields:
                if number in (8, 9):
                    value = [(n, prize.get(n, v)) for n, v in value]
                    value += [(n, v) for n, v in prize.items() if n not in dict(value)]
                out.append((number, changes.get(number, value)))
            out += [(n, v) for n, v in changes.items() if n not in dict(fields) and n in (11,)]
            found.append(spec.scenario)
            return out

        row = db.execute("SELECT data FROM liveevents WHERE id = ?", (spec.season,)).fetchone()
        fields = [(n, [(k, challenge(v) if k == 2 and dict(v).get(2) == spec.scenario else v)
                       for k, v in value] if n == 7 else value)
                  for n, value in rpc.decode(row[0] if row else b"")[0]]
        if not found:
            raise SystemExit(f"node {node['id']}: season {spec.season} has no scenario {spec.scenario}")
        db.execute("UPDATE liveevents SET data = ? WHERE id = ?", (encode(fields), spec.season))
    db.commit()
    db.close()
    return path.read_bytes()


MATCH_ASSET = re.compile(r"_(ANDROID|IPHONE)$|[^\x20-\x7e]")
ELITE = squad.ELITE     # card types: 0 bronze, 1 silver, 2 gold, 3 elite and up
MASTER = 4              # a master card's type, and its purple background, B4
MASTER_RATING = squad.MASTER_RATING     # an elite card rated this or better is a master
ICONS = 112658          # the Icons' team


def dynamic_face(kind: int, tags: str) -> bool:
    """Elite and better cards, and event cards (no BASE... tag), use the AS face."""
    return kind >= ELITE or not any(tag.startswith("BASE") for tag in (tags or "").split("|"))


def icon_art(team: int, rating: int):
    """The released game's whole card picture an Icon uses, players_19_p<id>_<this>:
    ICON1 is the red elite Icon card, ICON2 the purple master one. None for others."""
    if team != ICONS:
        return None
    return "ICON2" if rating >= MASTER_RATING else "ICON1"


ICON_FRONT = "CARDFRONT_ICON"
FRONT_SIZES = {"small": 0.75, "medium": 1, "large": 2}      # the layouts' units, against medium's


def icon_fronts() -> dict:
    """The card layouts an Icon's picture needs. The usual one writes the rating
    and position in the tier's colour on the background's corner tab; an Icon has
    no tab, so here they are white and inside the frame."""
    listed, found = original.entries(), {}
    for size, scale in FRONT_SIZES.items():
        if (name := f"{size}_CARDFRONT_DEFAULT") not in listed:
            continue

        def place(element, scale=scale):
            at = {"x": 29, "y": 12} if "_ratingLabel" in element[0] else {"y": 41}
            text = re.sub(r'color="0x\w+"', 'color="0xffffff"', element[0])
            for key, value in at.items():
                text = re.sub(rf' {key}="[^"]*"', f' {key}="{value * scale:g}"', text)
            return text

        layout = (original.FILES / listed[name][0]).read_text()
        layout = re.sub(r'<element [^\n]*bind-id="_(?:rating|position)Label"[^\n]*/>', place, layout)
        layout = re.sub(r"(#_positionLabel\.x = )\d+", rf"\g<1>{40 * scale:g}", layout)
        found[f"{size}_{ICON_FRONT}"] = layout.encode()
    return found


# A card's background by the rating it has now, in the ranges the layouts colour
# their writing by: bronze, silver, gold, elite, master and the dark blue of 100.
TIERS = (("#ovr < 60", "B0"), ("#ovr >= 60 && #ovr < 70", "B1"), ("#ovr >= 70 && #ovr < 80", "B2"),
         ("#ovr >= 80 && #ovr < 90", "B3"), ("#ovr >= 90 && #ovr < 100", "B4"),
         ("#ovr >= 100 & #ovr < 256", "C5"))
# The usual layouts, and ours that follow the rating (field 27 of a card).
TIER_FRONTS = {"CARDFRONT_DEFAULT": "CARDFRONT_TIER", "CARDFRONT_WHITE": "CARDFRONT_TIER",
               "CARDFRONT_NOCOUNTRY": "CARDFRONT_TIER_NOCOUNTRY"}


def tier_fronts() -> dict:
    """Card layouts whose background follows the rating, as their writing does, so
    that a trained card changes wherever it is shown. At 100 they write as the
    released game's white layout does, which is what its dark blue background takes."""
    listed, found = original.entries(), {}
    top = re.compile(r'<if expression="%s">.*?</if>' % re.escape(TIERS[-1][0]), re.S)
    for size in FRONT_SIZES:
        if (white := f"{size}_CARDFRONT_WHITE") not in listed:
            continue
        blocks = top.findall((original.FILES / listed[white][0]).read_text())
        for source, target in (("CARDFRONT_DEFAULT", "CARDFRONT_TIER"),
                               ("CARDFRONT_NOCOUNTRY", "CARDFRONT_TIER_NOCOUNTRY")):
            if (name := f"{size}_{source}") not in listed:
                continue
            layout = (original.FILES / listed[name][0]).read_text()
            white_writing = iter(blocks)
            if len(top.findall(layout)) == len(blocks):
                layout = top.sub(lambda _: next(white_writing), layout)

            def backgrounds(element):
                return "\n".join(f'<if expression="{when}">\n    ' +
                                 element[0].replace('begin-image="${#bgImage}"', f'image="backgrounds_{art}"') +
                                 "\n    </if>" for when, art in TIERS)

            layout, count = re.subn(r'<element [^\n]*bind-id="_cardBg"[^\n]*/>', backgrounds, layout)
            if count != 1:
                raise SystemExit(f"{name}: no card background to replace")
            found[f"{size}_{target}"] = layout.encode()
    return found


def player_cards(source: Path, chemistry: Path) -> bytes:
    """proto_PLAYERS as the released game reads it.

    * A card lists its face (7) and background (8) versions and the game takes
      the first; this 2018 copy lists one per card type in every card, so all
      came out bronze. Elite and better cards, and event cards, use the dynamic
      face (AS), also those that list no face version at all. Elite cards rated
      MASTER_RATING or better get the master background (B4).
    * The layouts (field 27) are tier_fronts()'s, which draw the background of the
      card's rating as it is now, so that training changes it.
    * An Icon whose card picture is in work/portraits/ uses it as its face. It
      draws the whole card, so the background behind it is blank (ICON), and
      its layout (field 27) is icon_fronts()'s.
    * An elite Icon rated below a master one has a further definition with the
      master picture, which it is shown as once trained that far (squad.shown).
    * Field 33 names the card's chemistry group (proto_CHEMISTRY_CONFIG). Most
      cards here hold a rating there instead, and the player's details screen
      crashes on a group that does not exist: they get the group most cards of
      their position have."""
    path = WORK / "players.db"
    shutil.copyfile(source, path)
    db = sqlite3.connect(path)
    groups = {dict(entry).get(1) for _, entry in rpc.decode(chemistry.read_bytes())[0]}
    rows = db.execute("SELECT id, cardType, tags, position, data, teamId, ovr FROM playerCards").fetchall()
    pictures = portraits()
    usual = {}                              # position: {group: cards}
    for _, _, _, position, data, _, _ in rows:
        if (group := dict(rpc.decode(data)[0]).get(33)) in groups:
            counts = usual.setdefault(position, {})
            counts[group] = counts.get(group, 0) + 1
    common = {position: max(counts, key=counts.get) for position, counts in usual.items()}
    def designed(card, kind, tags, data, team, rating) -> bytes:
        """The card's definition with the design of a card of this rating."""
        face = b"AS" if dynamic_face(kind, tags) else b""
        background = b"B%d" % (MASTER if kind == ELITE and rating >= MASTER_RATING else kind)
        icon = icon_art(team, rating)
        if icon and f"players_19_p{card % 1000000}_{icon}" in pictures:
            face, background = icon.encode(), b"ICON"
        fields = rpc.decode(data)[0]
        group = dict(fields).get(33)
        if group not in groups:
            group = common.get(position, b"BASE1")
        usual = dict(fields).get(27, b"").decode()
        front = (ICON_FRONT if background == b"ICON" else TIER_FRONTS.get(usual, usual)).encode()
        fields = [(n, face if n == 7 else background if n == 8 else front if n == 27 else
                   group if n == 33 else v) for n, v in fields]
        if face and 7 not in dict(fields):                      # some cards list no face version
            at = next(i for i, (n, _) in enumerate(fields) if n == 8)
            fields.insert(at, (7, face))
        return encode(fields)

    def redesigned(data: bytes, ident: int) -> bytes:
        """A master definition under another id."""
        fields = rpc.decode(data)[0]
        changes = {1: ident, 2: MASTER}
        missing = [(n, value) for n, value in changes.items() if n not in dict(fields)]
        return encode([(n, changes.get(n, v)) for n, v in fields] + missing)

    changed, trained = [], {}               # {new id: (the card's id, data)}
    for card, kind, tags, position, data, team, rating in rows:
        changed.append((designed(card, kind, tags, data, team, rating), card))
        if team == ICONS and kind == ELITE and rating < MASTER_RATING and (ident := squad.tier_id(card)):
            trained[ident] = card, redesigned(designed(card, kind, tags, data, team, MASTER_RATING), ident)
    db.executemany("UPDATE playerCards SET data = ? WHERE id = ?", changed)
    # Only the design is of the higher tier; the rating stays the card's own, which
    # training adds to.
    columns = [row[1] for row in db.execute("PRAGMA table_info(playerCards)")]
    for ident, (card, data) in trained.items():
        record = dict(zip(columns, db.execute("SELECT * FROM playerCards WHERE id = ?", (card,)).fetchone()))
        record |= {"id": ident, "cardType": MASTER, "data": data}
        db.execute(f"INSERT INTO playerCards VALUES ({', '.join('?' * len(columns))})",
                   [record[name] for name in columns])
    db.commit()
    db.close()
    return path.read_bytes()


def inset_button(path: Path) -> bytes:
    """The quiet button's picture with the margin the other buttons' pictures have
    (that of darkbutton_NEUTRAL_DISABLED). 13.0 stretches it over the whole button,
    and the 2018 one reaches its edges: Cancel stood much larger than Confirm. The
    corners are kept and only the middle is shortened, as the client slices it."""
    art = Image.open(path).convert("RGBA")
    width, height = art.size
    left, top, right, bottom, corner = 4, 6, 4, 6, 8
    small = Image.new("RGBA", art.size)

    def spans(length, before, after):
        """[(from, to)] in the old and new picture: first corner, middle, last."""
        new = length - before - after
        return [((0, corner), (before, before + corner)),
                ((corner, length - corner), (before + corner, before + new - corner)),
                ((length - corner, length), (before + new - corner, before + new))]

    for (x0, x1), (u0, u1) in spans(width, left, right):
        for (y0, y1), (v0, v1) in spans(height, top, bottom):
            small.paste(art.crop((x0, y0, x1, y1)).resize((u1 - u0, v1 - v0), Image.NEAREST), (u0, v0))
    out = io.BytesIO()
    small.save(out, "PNG")
    return out.getvalue()


def originals(names, apk):
    """What the mirrored 2018 content provides: manifest lines for files served
    from the mirror, replacements for those the client cannot read as they are,
    and the names covered. The APK's own files come first."""
    listed = original.entries()
    if not listed:
        return [], {}, set()
    for name in names - listed.keys():
        if (older := original.older_name(name)) in listed:
            listed[name] = listed[older]
    for name in names - listed.keys():
        # 12.4 names the engine's databases as paths; the 2018 list as resources.
        if path := re.fullmatch(r"gameplay/v\d+/(attribdb|attribdbgameplay|setplaydata)(_64)?/(\w+)\.\w+", name):
            # arm64 needs the 64-bit attribute databases, whether or not the path says so.
            wide = "_64" if path[1].startswith("attribdb") and (path[2] or GAME == 13) else ""
            older = f"v1_{path[1]}{wide}_{path[3].upper()}"
            if older in listed:
                listed[name] = listed[older]
    for name, stand_in in STAND_INS.items():
        if name not in listed and stand_in in listed:
            listed[name] = listed[stand_in]
    # 13.0 spells some model and texture names with one more field, or another
    # id, than the 2018 list: the file it means is the one with the shorter name.
    for name in names - listed.keys():
        for pattern, older in NEWER_NAMES:
            if (m := re.fullmatch(pattern, name)) and (target := m.expand(older)) in listed:
                listed[name] = listed[target]
                break
    # 13.0 runs Lua 5.3; the 2018 render scripts are Lua 5.1 bytecode, which it
    # cannot load. It gets the newer game's scripts instead (donor_sources).
    if GAME == 13:
        listed.pop("fifagen3_LUA", None)
    for name in apk.keys() - {"db_EN_US"}:      # the language database is the exception
        listed.pop(name, None)
    # Our client opens databases without a key, so serve them decrypted.
    locked = {name: entry[0] for name, entry in listed.items()
              if name.startswith("db_") and original.encrypted(entry[0])}
    plain = original.decrypted(set(locked.values()))
    replaced = {name: plain[src].read_bytes() for name, src in locked.items() if name in names}
    if "db_EN_US" in replaced:
        replaced["db_EN_US"] = add_strings(plain[locked["db_EN_US"]], apk["db_EN_US"])
    for name, change in (("mainmenu_MAINMENU", retail_menu), ("proto_HUB_CONFIG", hub_config),
                         ("xml_REWARDS_PREVIEW", rewards_preview),
                         ("xml_MATCH_START_OVERLAY_FLOW_CONFIG", start_flows), (club.LOGOS, logo_config)):
        if name in names & listed.keys():
            replaced[name] = change((original.FILES / listed[name][0]).read_bytes())
    if GAME == 13:                              # the drills' scripts, for Lua 5.3
        with zipfile.ZipFile(build_apk.APK) as z:
            library = z.read(build_apk.LIB)
        for name in names & listed.keys():
            if name.startswith("v1_skillgames_TUTORIAL_"):
                data = (original.FILES / listed[name][0]).read_bytes()
                if (ended := drill_scripts.finish(data)) != data:
                    replaced[name] = ended
            if name.startswith("v1_sglibs_"):
                data = (original.FILES / listed[name][0]).read_bytes()
                if (fixed := drill_scripts.repair(name, data, library)) != data:
                    replaced[name] = fixed
    if GAME == 13 and "darkbutton_BTN_BG_SMALL" in names & listed.keys():
        replaced["darkbutton_BTN_BG_SMALL"] = inset_button(original.FILES / listed["darkbutton_BTN_BG_SMALL"][0])
    if "proto_SEASONS" in names & listed.keys():
        replaced["proto_SEASONS"] = seasons(original.FILES / listed["proto_SEASONS"][0])
    # 13.0 reads players from db_PLAYER_BASE (program cards from db_PLAYER_PROGRAM,
    # which stays empty); the tables are the same.
    players = {"proto_PLAYERS", "db_PLAYER_BASE"} & names
    if players and "proto_PLAYERS" in listed:
        cards = player_cards(original.FILES / listed["proto_PLAYERS"][0],
                             original.FILES / listed["proto_CHEMISTRY_CONFIG"][0])
        replaced.update(dict.fromkeys(players, cards))
    # The opposing side asks for the kit of team 6004, which in this data is a
    # red-and-green test pattern: it wears the kit of the team played (242).
    for kind in ("ANDROID", "IPHONE"):
        if f"kit_KIT_242_0_0_{kind}" in listed:
            listed[f"kit_KIT_6004_5_0_{kind}"] = listed[f"kit_KIT_242_0_0_{kind}"]
    lines = [f"{name}\tcdn:{src}\t{length}\t{crc}" for name, (src, length, crc) in listed.items()
             if name not in locked and name not in replaced]
    return lines, replaced, set(listed)


def xml_skeleton(name: str) -> bytes:
    """An empty but well-shaped document for a config, read off its parser in
    decomp/src: every element taken directly from the root, with the attributes
    read from it set to 0. Falls back to a bare root without the decompilation."""
    elements = {}
    for path in (ROOT / "decomp" / "src").rglob("*.c"):
        text = path.read_text(errors="replace")
        if f'"{name}"' not in text:
            continue
        for body in re.split(r"\n// ---- ", text):
            if not re.search(r"::parseXML\s*\(", body):
                continue
            # "x.node" on the root, the element name, then perhaps ".att" and its name.
            for m in re.finditer(r"\*param_\d \+ 0xa8\)\)(?:.*\n){1,3}?\s*hx_String\([^,]+,\"(\w+)\"", body):
                attributes = elements.setdefault(m[1], set())
                after = re.match(r"(?:.*\n){1,3}?.*\+ 0xa4\)\)(?:.*\n){1,3}?\s*hx_String\([^,]+,\"(\w+)\"", body[m.end():])
                if after and "+ 0xa8" not in after[0]:
                    attributes.add(after[1])
    body = "".join(f"  <{e}" + "".join(f' {a}="0"' for a in sorted(at)) + "/>\n" for e, at in elements.items())
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<data>\n{body}</data>\n'.encode()


def game_database() -> bytes:
    """proto_*: an empty database with every table the client's SQL declares."""
    apk, engine, _ = GAMES[GAME]
    with zipfile.ZipFile(apk) as z:
        lib = z.read(engine)
    path = WORK / "game.db"
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    for m in re.finditer(rb"CREATE TABLE IF NOT EXISTS (\w+) \([^\0;]+\);", lib):
        if m[1] not in (b"session", b"context", b"event"):      # telemetry tables
            db.execute(m[0].decode())
    # Queried by the client; 13.0 no longer declares them (12.4 did).
    db.execute("CREATE TABLE IF NOT EXISTS players (id INT PRIMARY KEY NOT NULL, data BLOB NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS playerCards "
               "(id INT PRIMARY KEY NOT NULL, data BLOB NOT NULL, year INT, ovr INT)")
    # The client queries this table by "position", unlike the declaration above.
    db.execute("DROP TABLE IF EXISTS playersRatingFormula")
    db.execute("CREATE TABLE playersRatingFormula (position INT PRIMARY KEY NOT NULL, data BLOB NOT NULL)")
    # One blank com.ea.fifa PlayerRatingFormula per position id: 1 position,
    # 2 ratingLow, 3 ratingHigh, no ability weights.
    db.executemany("INSERT INTO playersRatingFormula VALUES (?, ?)",
                   ((n, bytes([0x08, n, 0x10, 0, 0x18, 99])) for n in range(64)))
    db.commit()
    db.close()
    return path.read_bytes()


def game_animations() -> bytes:
    """The gameplay animations 13.0 reads as one archive; the newer game has them
    in numbered ones."""
    parts = donor_sources({f"v1_fifagen3_ANT_1_GAME_{n}_CBAC" for n in range(64)})
    files = {}
    for part in parts.values():
        files.update(ebig.unpack(part))
    return ebig.pack(files) if files else b""


def archive_packages(donor: dict, bundle: bytes):
    """13.0 opens its animation packages as data/<name>.cbac inside the archives it
    mounts. The released game's bundle (v1_fifagen3_EBOS) holds the same assets as
    two such files, common.cbac and ant.cbac: serve those two in the physics
    archive, under names 13.0 opens, and leave the other packages empty (the
    engine skips a package it cannot open)."""
    whole = ebig.unpack(bundle)
    for name in list(donor):
        if found := re.fullmatch(r"v\d+_fifagen3_(\w+_PKG|USEDINGAME)", name):
            files = {f"data/unused_{found[1].lower()}": bytes(16)}
            if found[1] == "PHYSICS_PKG":
                files = {"data/common.cbac": whole["data/common.cbac"],
                         "data/physics_pkg.cbac": whole["data/ant.cbac"]}
            donor[name] = ebig.pack(files)


def donor_sources(wanted):
    """{name: bytes} from the newer game's cache; v6_ names match its dev_ names."""
    out = {}
    for package, (folder, mapping) in DONOR_BUNDLED.items():
        if (ROOT / "ref27" / package).is_file():
            with zipfile.ZipFile(ROOT / "ref27" / package) as z:
                # The engine prefixes its data version (v6_ in 12.4, v1_ in 13.0).
                for name in wanted:
                    ident = mapping.get(re.sub(r"^v\d+_", "v6_", name))
                    if ident:
                        out[name] = z.read(folder + ident)
    archive = ROOT / "ref27" / "cache_fcm.tar"
    if not archive.is_file():
        return out
    with tarfile.open(archive) as t:
        members = {m.name.removeprefix("cache_fcm/"): m for m in t.getmembers() if m.isfile()}
        index = json.load(t.extractfile(members["resources.cache"]))["files"]
        ids = {r["n"]: r["i"] for r in index}
        for name in wanted:
            for candidate in (name, re.sub(r"^v\d+_", "dev_", name)) if name not in out else ():
                if candidate in ids and ids[candidate] in members:
                    out[name] = t.extractfile(members[ids[candidate]]).read()
                    break
    return out


GOLD = (255, 226, 128), (212, 160, 40)  # the joker hat, top to bottom


def wildcard_icon() -> dict:
    """{"icon_ICONWILDCARD": the joker hat that stands where an Icon's crests would
    in the chemistry view}. The 2018 content does not hold it; the newer game's
    cache has the hat on its silver Trickster badge, which it is cut out of and
    gilded."""
    archive = ROOT / "ref27" / "cache_fcm.tar"
    if not archive.is_file():
        return {}
    with tarfile.open(archive) as t:
        index = json.load(t.extractfile("cache_fcm/resources.cache"))["files"]
        ident = next((r["i"] for r in index if r["n"] == "playstyle_128_PLAYSTYLE_TRICKSTER_1"), None)
        if not ident:
            return {}
        badge = Image.open(io.BytesIO(t.extractfile("cache_fcm/" + ident).read())).convert("RGBA")
    # The hat is the dark part of the light badge, well inside its (also dark) rim.
    inside = badge.getchannel("A").filter(ImageFilter.MinFilter(15))
    shape = badge.convert("L").point(lambda light: max(0, min(255, (125 - light) * 5)))
    hat = (25, 16, 105, 74)
    badge, shape = badge.crop(hat), ImageChops.multiply(shape.crop(hat), inside.crop(hat))
    side = max(badge.size) + 4
    image = Image.new("RGBA", (side, side), (*GOLD[1], 0))
    ramp = Image.linear_gradient("L").resize(badge.size)        # 0 at the top, 255 below
    gold = Image.composite(Image.new("RGB", badge.size, GOLD[1]), Image.new("RGB", badge.size, GOLD[0]), ramp)
    gold.putalpha(shape)
    image.paste(gold, ((side - badge.width) // 2, (side - badge.height) // 2))
    out = io.BytesIO()
    image.resize((64, 64), Image.LANCZOS).save(out, "PNG")
    return {"icon_ICONWILDCARD": out.getvalue()}


def add_config_sections(data: bytes) -> bytes:
    """Insert the sections this client needs into a newer xml_SYSTEM_CONFIG."""
    extra = (ROOT / "content" / "system_config_additions.xml").read_text()
    extra = re.sub(r"<!--.*?-->\s*", "", extra, flags=re.S).encode()
    for section in re.findall(rb"^<(\w+)>", extra, re.M):
        if b"<" + section + b">" in data:
            raise SystemExit(f"xml_SYSTEM_CONFIG already has <{section.decode()}>")
    end = data.rindex(b"</System>")
    return data[:end] + extra + data[end:]


def art_sources():
    """{resource name: image} from content/art.json: artwork the 2019 APK bundles
    under random file names, matched by hand to the names the client asks for.
    The file ids are ours to list; the images stay in the APK."""
    apk = GAMES[12][0]
    if not apk.is_file():
        return {}
    with zipfile.ZipFile(apk) as z:
        return {name: z.read(BUNDLED + ident)
                for name, ident in json.loads((ROOT / "content" / "art.json").read_text()).items()}


def probe_art(name):
    """FM19_PROBE_ART=<file of names>: draw each listed image as its own solid
    colour, to find out which name a screen draws where."""
    listing = os.environ.get("FM19_PROBE_ART")
    names = Path(listing).read_text().split() if listing else []
    if name not in names:
        return None
    n = names.index(name)
    r, g, b = colorsys.hsv_to_rgb(n * 0.6180339887 % 1, 0.9 if n % 2 else 0.6, 1 if n % 3 else 0.7)
    return png(32, 32, (int(r * 255), int(g * 255), int(b * 255), 255))


PORTRAIT = re.compile(r"players_\d+_p\d+(_AS|_ICON[12])?$")    # a player card's picture


ICON_WINDOW = (61, 18, 200, 173)        # the photograph in a 256 x 256 Icon card picture


def elite_icons(found: dict) -> dict:
    """Red Icon cards for the Icons the site has only the master picture of (Shearer
    and Gerrard among them): another Icon's red card, with this one's photograph
    from the master picture in its window."""
    red = sorted(name for name in found if name.endswith("_ICON1"))
    if not red:
        return {}

    def open_picture(name):
        return Image.open(io.BytesIO(found[name])).convert("RGBA")

    frame, made = open_picture(red[0]), {}
    for name in found:
        wanted = name.removesuffix("_ICON2") + "_ICON1"
        if not name.endswith("_ICON2") or wanted in found:
            continue
        card, out = frame.copy(), io.BytesIO()
        card.paste(open_picture(name).crop(ICON_WINDOW), ICON_WINDOW[:2])
        card.save(out, "PNG")
        made[wanted] = out.getvalue()
    return made


def portraits():
    """Card pictures kept locally (work/portraits/<resource name>, PNG): the
    original content list has none."""
    folder = ROOT / "work" / "portraits"
    found = {p.name: p.read_bytes() for p in folder.glob("*") if PORTRAIT.match(p.name)}
    found.update(elite_icons(found))
    if GAME == 13:          # the FIFA 20 engine asks for the same cards as players_20_...
        found.update({name.replace("players_19_", "players_20_"): data for name, data in found.items()})
    found["backgrounds_ICON"] = png(256, 256, (0, 0, 0, 0))     # behind an Icon's picture
    return found


def text_database(table: str) -> bytes:
    """An empty table of strings, shaped like the language database."""
    path = WORK / "text.db"
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.execute(f"CREATE TABLE {table} (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.commit()
    db.close()
    return path.read_bytes()


def placeholder(name):
    if PORTRAIT.match(name):
        return png(8, 8, (0, 0, 0, 0))
    if name.startswith("xml_") and name != "xml_MISSINGCHARMAP":
        return xml_skeleton(name)
    # The player databases too (13.0 added db_PLAYER_*): right tables, no players.
    if name.startswith(("proto_", "players_", "db_PLAYER", "db_REWARDS")):
        return game_database()
    if re.match(r"db_\w+_TEXT_CONFIG$", name):         # texts 13.0 added: none
        return text_database(name)
    if name == "xml_MISSINGCHARMAP":
        return b'<?xml version="1.0" encoding="UTF-8"?>\n<data>\n  <missingchar/>\n</data>\n'
    # Only interface textures can be faked; engine data and documents cannot.
    if name != name.lower() and not re.match(r"(v\d+|fifagen3|audio|xml|lang|db|proto|component|config)_", name):
        # Invisible, so that text and real images stay readable; buttons and
        # banners get a flat colour to show where they are.
        if name == "taptobegin_BANNER":      # yellow, as in the original
            return png(360, 40, (243, 240, 25, 255), border=(214, 214, 34, 255))
        if name.startswith("common_LIST_BUTTON"):
            return png(8, 8, (20, 40, 90, 220))
        return png(8, 8, (255, 255, 255, 40 if "SPINNER" in name else 0))
    return None


def main():
    """gather_content.py [--game 12|13] [trace log ...]"""
    global GAME, WORK
    args = sys.argv[1:]
    if args[:1] == ["--game"]:
        GAME, args = int(args[1]), args[2:]
    WORK = SHARED / str(GAME)
    WORK.mkdir(parents=True, exist_ok=True)
    (SHARED / "custom").mkdir(exist_ok=True)
    (WORK / "files").mkdir(exist_ok=True)
    listing = WORK / "names.txt"
    names = set(listing.read_text().split()) if listing.is_file() else set()
    for log in args:
        for m in re.finditer(r"FM19\s*: res (\S+)", Path(log).read_text(errors="replace")):
            names.add(SUFFIX.sub("", m[1]))
    apk = apk_sources()
    art, drawn = art_sources(), draw_ui.images() | wildcard_icon()
    faces = portraits()
    # The splash screen needs the APK's first; artwork of our own is listed even
    # before a trace has seen the client ask for it.
    names |= apk.keys() | art.keys() | drawn.keys() | faces.keys() | {"component_SEASONAL"}    # named in our config
    names |= {"proto_SEASONS", "xml_REWARDS_PREVIEW"}    # rewritten
    names |= store_art()
    names |= {picture for offer in store.offers() for picture in (offer.tile, offer.art)}
    fronts = icon_fronts() | tier_fronts()
    names |= fronts.keys()
    if GAME == 13:      # a player's shared character data is asked for by an id this game made up
        names |= {f"charactercmn_CHARACTERCMN_{n}_0_ANDROID" for n in range(1, 400)}
    listing.write_text("\n".join(sorted(names)) + "\n")
    # Files written for this project (content/, in git) and local ones (work/).
    # Later folders win: content/<game>/ overrides content/ for one version.
    custom = {p.name: p.read_bytes() for folder in (SHARED / "custom", ROOT / "content", ROOT / "content" / str(GAME))
              if folder.is_dir() for p in folder.iterdir()
              if p.is_file() and not p.name.endswith(("_additions.xml", ".properties", ".json"))}
    for key, data in list(custom.items()):      # same files under 13.0's version tag
        custom.setdefault(re.sub(r"_V6$", "_V1", re.sub(r"^v6_", "v1_", key)), data)
    lines, replaced, covered = originals(names, apk)
    replaced.update(fronts)
    tiles = store_tiles()
    names |= tiles.keys()
    replaced.update(tiles)
    lines = [line for line in lines if line.partition("\t")[0] not in tiles]   # not the mirror's file
    if GAME == 13:
        names |= {"db_REWARDS_PREVIEW", "db_CARDPACKS_TEXT_CONFIG"} | {pack.image for pack in used_packs()}
        replaced["db_REWARDS_PREVIEW"] = rewards_database()
        replaced["db_CARDPACKS_TEXT_CONFIG"] = cardpacks_database()
    donor = donor_sources(names - apk.keys() - custom.keys() - covered)
    if GAME == 13 and "fifagen3_LUA" in donor:      # calls this engine lacks
        donor["fifagen3_LUA"] = lua_patch.patch(donor["fifagen3_LUA"])[0]
    if GAME == 13:
        archive_packages(donor, (original.FILES / original.entries()["v1_fifagen3_EBOS"][0]).read_bytes())
        if "v1_fifagen3_ANT_1_GAME_CBAC" in names and (choosers := game_animations()):
            donor["v1_fifagen3_ANT_1_GAME_CBAC"] = choosers
            custom.pop("v1_fifagen3_ANT_1_GAME_CBAC", None)
    wanted, origin, missing, sources = [], {}, [], {}
    for line in lines:
        name = line.partition("\t")[0]
        if probe_art(name):
            covered.discard(name)               # probed below instead
            continue
        wanted.append(line)
        sources[name] = "original"
    if lines:
        origin["original"] = len(wanted)
    for name in sorted(names):
        if name in sources:
            continue
        for label, source in (("original", replaced), ("custom", custom), ("portrait", faces), ("drawn", drawn),
                              ("art", art), ("apk", apk), ("donor", donor)):
            if name in source:
                data = source[name]
                break
        else:
            # A missing translation of a picture is left out: the client then
            # shows the plain one, which a blank stand-in would hide.
            if LOCALISED.search(name) and LOCALISED.sub("", name) in names:
                continue
            # Likewise a match asset that does not exist: the engine then tries the
            # next file its script names, and cannot parse a blank picture.
            if MATCH_ASSET.search(name):
                continue
            label, data = "placeholder", placeholder(name)
        if probe := probe_art(name):
            data, label = probe, "probe"
        if data is None:
            missing.append(name)
            continue
        if name == "xml_SYSTEM_CONFIG" and label == "donor":
            data = add_config_sections(data)
        path = WORK / "files" / name
        path.write_bytes(data)
        wanted.append(f"{name}\t{path}")
        origin[label] = origin.get(label, 0) + 1
        sources[name] = label
    (WORK / "wanted.txt").write_text("\n".join(wanted) + "\n")
    subprocess.run([sys.executable, ROOT / "tools" / "make_manifest.py", str(GAME), WORK / "wanted.txt"], check=True,
                   stdout=subprocess.DEVNULL)
    (WORK / "origin.json").write_text(json.dumps(sources, indent=1))
    print(f"game {GAME}: {len(names)} names: {origin}, {len(missing)} unresolved")
    print(" ".join(missing))


if __name__ == "__main__":
    main()
