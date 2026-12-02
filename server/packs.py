"""The card packs that rewards come in.

A reward with items makes the client open a pack (notifications.py), so a node that
pays currency has its event name a pack. The same pack can serve many events. Each
pack is a row of 13.0's db_CARDPACKS_TEXT_CONFIG (tools/gather_content.py).
"""
from dataclasses import dataclass

import currencies
import rpc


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
contents = {}       # {pack id: {currency name: amount}} of what a reward put in it last


def get(key: str) -> Pack:
    return PACKS[key]


def by_id(ident: int):
    return next((pack for pack in PACKS.values() if pack.id == ident), None)


def fill(ident: int, amounts: dict):
    contents[ident] = amounts


def opened(ident: int) -> bytes:
    """What is in a pack (card/pack/open2), already credited by the reward that sent it:
    PackItemViewList {1 itemsList: PackItemView {1 type (3 currency),
    3 genericCurrency {1 currencyRef, 2 value}}}."""
    known = currencies.ids()
    return b"".join(rpc.group(1, rpc.integer(1, 3) + rpc.group(3, rpc.integer(1, known[name]) + rpc.integer(2, amount)))
                    for name, amount in contents.get(ident, {}).items() if name in known)
