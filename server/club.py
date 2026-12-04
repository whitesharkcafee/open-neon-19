"""How the manager's club looks, and the game's preferences.

    game/user/team/set?teamId=<team>   the club: its crest, and the kits it wears
    game/user/uniform/set/<team>       another club's kits in their place; 0, its own
    game/user/logo/set/<logo>          the manager's logo, one of xml_USER_LOGOS_CONFIG
    game/user/settings/set             the preferences, com.ea.fifa.generated.user.Settings,
                                       which game/user/settings gives back as they came
Reply to game/user/inventory: com.ea.fifa.generated.user.Inventory
    3 unlockedUserLogoList, 4 unlockedUniformList (the clubs whose kits may be worn)

Nothing here is bought or won: every logo with its picture is open, and the kits of
the clubs content/club.json lists.
"""
import json
import re
from pathlib import Path

import rpc
import squad
import users

FILE = Path(__file__).resolve().parent.parent / "content" / "club.json"
LOGOS = "xml_USER_LOGOS_CONFIG"
TEAM_LOGO = 4           # the logo that is the club's own crest


def kits() -> list:
    return json.loads(FILE.read_text())["kits"]


def logos(xml: str, art: set) -> tuple:
    """(the logo file with its pictures renamed to ones among `art`, the ids of the
    logos to open, one for each picture). The file asks for legacylogo<year>_S<season>_<name>,
    which the released content holds as logosmall_<name>."""
    def renamed(found: re.Match) -> str:
        season, name = found[1], found[2]
        later = (f"S{season}{name}", f"{name}S{season}") if season != "1" else ()
        return next((f"logosmall_{n}" for n in (*later, name) if f"logosmall_{n}" in art), found[0])

    xml = re.sub(r"legacylogo\d+_S(\d)_(\w+)", renamed, xml)
    opened, seen = [], set()
    bare = re.sub(r"<!--.*?-->", "", xml, flags=re.S)
    for logo, body in re.findall(r'<logo id="(\d+)"(.*?)</logo>', bare, re.S):
        pictures = tuple(re.findall(r'begin-image="([^"]+)"', body))
        usable = int(logo) == TEAM_LOGO or (pictures and all(p in art for p in pictures))
        if usable and pictures not in seen:
            seen.add(pictures)
            opened.append(int(logo))
    return xml, opened


def open_logos() -> list:
    if not squad.available():
        return []
    art = squad.listed()
    return logos(squad.mirrored(LOGOS).read_text(encoding="utf-8", errors="replace"), art)[1]


def inventory() -> bytes:
    out = b"".join(rpc.integer(3, logo) for logo in open_logos())
    return out + b"".join(rpc.integer(4, team) for team in (0, *kits()))


def choose(what: str, value: int) -> bytes:
    """what: "team", "logo" or "uniform"."""
    users.choose(what, value)
    return b""


def preferences() -> bytes:
    return users.preferences()


def set_preferences(payload: bytes) -> bytes:
    if payload:
        users.set_preferences(payload)
    return b""
