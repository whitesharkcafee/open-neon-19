"""The card packs that rewards come in.

A reward with items makes the client open a pack (notifications.py), so a node that
pays currency has its event name a pack. The same pack can serve many events. Each
pack (an event's, or one on sale in store.py) is a row of 13.0's db_CARDPACKS_TEXT_CONFIG (tools/gather_content.py).
"""
from dataclasses import dataclass

import currencies
import rpc
import squad


@dataclass(frozen=True)
class Pack:
    key: str            # what content/events.json calls it
    name: str           # its name and id in the 2018 files' xml_CARDPACKS_TEXT_CONFIG and proto_CARDPACKIDMAP
    id: int
    title: str          # the key of its title text
    image: str          # a resource: its artwork (content/art.json)
    colour: int


# ftue_tutorialFiller of the 2018 files, with the ball pack the released game showed.
PACKS = {pack.key: pack for pack in (
    Pack("kickoff", "ftue_tutorialFiller", 1648958703, "ftue_Pack", "storepack_PACK_KICKOFF", 16441949),
)}
# What reaching a manager level gives comes in this one (an original pack that
# neither the events nor the store use).
LEVEL = Pack("level", "vip_lvl4_rewardpack", 1169306547, "packtxt_accountLVL", "storepack_PACK_WELCOME", 16441949)
# The store's packs each take a pack of the original files that no event uses: this
# one first, then the campaign rewards'.
FIRST_SPARE = ("Beta_EliteFirstWin", 1100286640)
contents = {}       # {pack id: ({currency name: amount}, [card definition])} put in it last


def get(key: str) -> Pack:
    return PACKS[key]


def spare() -> list:
    """[(name, id)] of the original packs the store can use (proto_CARDPACKIDMAP:
    entries {1 name, 2 id})."""
    if not squad.available():
        return [FIRST_SPARE]
    entries = (dict(entry) for _, entry in rpc.decode(squad.mirrored("proto_CARDPACKIDMAP").read_bytes())[0])
    return [FIRST_SPARE] + sorted((e[1].decode(), e[2]) for e in entries
                                  if e[1].startswith(b"Campaign_") and 0 < e[2] < 2**31)


def sold(slot: int, title: str, image: str) -> Pack:
    """The pack of the store's offer number `slot`."""
    name, ident = spare()[slot]
    return Pack(f"store{slot}", name, ident, title, image, 16441949)


def known(ident: int) -> bool:
    """Whether this is an event's pack, or one something has been put in."""
    return ident in contents or any(pack.id == ident for pack in (*PACKS.values(), LEVEL))


def fill(ident: int, amounts: dict, cards=()):
    contents[ident] = (amounts, list(cards))


def opened(ident: int) -> bytes:
    """What is in a pack (card/pack/open2), already credited by whatever sent it:
    PackItemViewList {1 itemsList: PackItemView {1 type (2 player, 3 currency),
    2 playerCard: PlayerCard, 3 genericCurrency {1 currencyRef, 2 value}}}."""
    known = currencies.ids()
    amounts, cards = contents.get(ident, ({}, []))
    players = b"".join(rpc.group(1, rpc.integer(1, 2) + rpc.group(2, squad.opened(card))) for card in cards)
    return players + b"".join(
        rpc.group(1, rpc.integer(1, 3) + rpc.group(3, rpc.integer(1, known[name]) + rpc.integer(2, amount)))
        for name, amount in amounts.items() if name in known)
