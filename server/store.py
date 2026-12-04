"""The store: what it offers, and buying it.

content/store.json holds the offers (edited by hand or with tools/event_editor.py):

    category  a tab of the store: id, title, offers
    offer     a pack on sale: id (850001 and up), title, description, tile (its
              picture in the store), art (the pack shown as it is opened), currency
              (COIN, CASH or CASHGEM), price, players (where its players come from) and,
              optional, second: a price in another currency, {currency, price},
              to pay instead, on a button of its own; and contents: coins, points and items it always gives, as
              [{"item": <currency name>, "amount": <n>}]

players is one of
    "filter"  cards players, drawn from those that fit: min_rating, optional
              max_rating, kinds (a list from KINDS; none listed means any) and trade
              ("tradeable" or "untradeable"; without it either), and variety, how
              many different players it draws from (POOL_SIZE if not given)
    "chosen"  cards players, drawn from the card ids listed in chosen
    "none"    no players; it needs contents

The store writes the title and description over the top of the tile itself.
Titles and descriptions are texts, or keys of texts the game has, as in
content/events.json. Like that file it is read afresh when it changes; texts,
pictures and the players also need tools/gather_content.py.

game/store/get_config_by_type/<type> replies com.ea.fifa.generated.store.StoresView
{1 config: StoreConfig {1 categoriesList: StoreCategoryDef {1 name, 2 hal,
3 sortOrder, 4 hidden, 5 itemsList: CompletableObjectDef, 9 storeType, 10 currencyType}}} (the top
bar shows that balance, and the client crashes without it). Field
numbers of an item, from the 13.0 engine's parser:
    99 id, 1 name, 2 title, 3 description (both text keys), 4 sortOrder,
    6 completionLimit, 10 reward: MultiPackRewardDef {1 packIdList,
    2 packCountList, 3 description, 5 rewardPreviewID},
    13 slotsList: SlotDef {1 order, 2 cost: GenericCurrencyValue {1 currencyRef,
    2 value}}, 14 slotsCompletionLimit, 15 resource (picture), 16 showTimer,
    17 hideOnCooldown, 18 hideOnLimitReached, and for a second price
    11 GenericCurrencyValue, 12 its completion limit
A price with a completion limit (12, 14) gets a taller button, with a dark strip
above it for the purchases left; ours have none.
The client drops the whole reply, without a word, if a field it requires is
missing (isInitialized): all of the above but 5, 13 and 14 of an item and 5 of
a category.

game/store/buy/<item id>/... charges the price and sends the pack as a reward
notification, which the client opens (notifications.py, packs.py). The second
price's button asks game/store/buy_with_wildcard/<item id>/... instead.
"""
import json
import random
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import currencies
import events
import notifications
import packs
import rpc
import squad
import users

FILE = Path(__file__).resolve().parent.parent / "content" / "store.json"
STORE_TYPE = "BASE"                     # server/data/settings.json: STORE_TYPE_BASE
POOL_SIZE = 30      # cards a pack draws from, unless it says otherwise
MAX_POOL = 200      # each needs its pictures fetched and published
FIRST_ID = 850001
CURRENCIES = {"COIN": "Coins", "CASH": "FIFA Points", "CASHGEM": "Gems"}      # what a price can be in
SOURCES = ("filter", "chosen", "none")
KINDS = {"bronze": "Bronze", "silver": "Silver", "gold": "Gold", "elite": "Elite", "master": "Master", "icon": "Icon"}
TRADE = ("tradeable", "untradeable")
BALANCES = ("COIN", "CASH", "CASHGEM", "XP")    # contents besides the items (currencies.items)
# The pictures a pack can have in the store, of the original files (300 by 476).
TILES = {**{f"storetile_TILE_{name}": label for name, label in (
    ("WELCOME", "Welcome"), ("DAYONE", "Day one"), ("TOTW", "Team of the week"), ("POTM", "Player of the month"),
    ("TH", "TH"), ("LEAGUES_DYBALA", "Leagues: Dybala"), ("LEAGUES_BOOST", "Leagues: boost"),
    ("LEAGUES_BOOST_BUNDLE", "Leagues: boost bundle"), ("LEAGUES_COINS", "Leagues: coins"),
    ("LEAGUES_COINS_BUNDLE", "Leagues: coins bundle"), ("LEAGUES_XP", "Leagues: XP"),
    ("LEAGUES_XP_BUNDLE", "Leagues: XP bundle"))},
    **{f"storetile_TILE_COINS_{n}": f"Coins {n}" for n in range(1, 7)},
    **{f"storetile_TILE_MTX_{n}": f"FIFA Points {n}" for n in range(1, 7)},
    **{f"storetile_TILE_STAMINA_{n}": f"Energy {n}" for n in range(1, 4)}}
# The pack shown as it is opened: resources of the original files, and one of ours.
ART = {"storepack_PACK_BETA": "Beta", "storepack_PACK_BEGINNER": "Beginner", "storepack_PACK_WELCOME": "Welcome",
       "storepack_PACK_DAYONE": "Day one", "storepack_PACK_KICKOFF": "Kick-Off", "storepack_PACK_LEAGUES": "Leagues",
       "storepack_PACK_TOTW": "Team of the week", "storepack_PACK_POTM": "Player of the month",
       "storepack_PACK_DOM": "DOM", "storepack_PACK_TH": "TH", "storepack_PACK_MTX": "MTX"}


@dataclass(frozen=True)
class Offer:
    id: int
    title: str          # text keys
    description: str
    record: dict        # as in the file

    def __getattr__(self, name):
        if name in ("tile", "art", "currency", "price", "players"):
            return self.record[name]
        raise AttributeError(name)

    @property
    def prices(self) -> list:
        """[(currency, amount)]: what it can be paid with, either one."""
        second = self.record.get("second")
        return [(self.currency, self.price)] + ([(second["currency"], second["price"])] if second else [])

    @property
    def cards(self) -> int:
        """Player cards in a pack."""
        return 0 if self.players == "none" else self.record["cards"]

    @property
    def amounts(self) -> dict:
        return {e["item"]: e["amount"] for e in self.record.get("contents", [])}

    @property
    def pack(self) -> packs.Pack:
        """The card pack it opens as: one of its own, so that it has its own title."""
        return packs.sold(self.id - FIRST_ID, self.title, self.art)


_cache = {}


def load() -> dict:
    stat = FILE.stat()
    key = (FILE, stat.st_mtime_ns, stat.st_size)
    if _cache.get("key") != key:
        _cache.update(key=key, doc=json.loads(FILE.read_text()))
    return _cache["doc"]


def _offer(record: dict) -> Offer:
    return Offer(record["id"], events.text_key("offer", record, "title"),
                 events.text_key("offer", record, "description"), record)


def categories() -> list:
    """[(title key, [Offer])], in the order the store lists them."""
    return [(events.text_key("category", c, "title"), [_offer(o) for o in c["offers"]]) for c in load()["categories"]]


def offers() -> list:
    return [offer for _, listed in categories() for offer in listed]


def strings() -> dict:
    """{key: text} for the texts written out in full, which the gatherer publishes."""
    found = {}
    for category in load()["categories"]:
        for owner, record in (("category", category), *(("offer", o) for o in category["offers"])):
            for field in ("title", "description"):
                if (key := events.text_key(owner, record, field)) and key != record[field]:
                    found[key] = record[field]
    return found


def _whole(value, low, high) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _player_problems(offer: dict) -> list:
    """What is wrong with where a pack's players come from."""
    source = offer.get("players")
    if source not in SOURCES:
        return ["say where its players come from"]
    if source == "none":
        return [] if offer.get("contents") else ["without players it needs coins, points or items"]
    if not _whole(offer.get("cards"), 1, 11):
        return ["it holds 1 to 11 players"]
    if source == "chosen":
        chosen = offer.get("chosen")
        if not isinstance(chosen, list) or not all(_whole(c, 1, 2**31 - 1) for c in chosen):
            return ["list the players it can give"]
        if len(set(chosen)) != len(chosen):
            return ["a player is listed twice"]
        if len(chosen) < offer["cards"]:
            return [f"it holds {offer['cards']} players but only {len(chosen)} are listed"]
        return []
    if not _whole(offer.get("min_rating"), 1, 200):
        return ["the lowest rating must be a whole number above zero"]
    if "max_rating" in offer and not _whole(offer["max_rating"], offer["min_rating"], 200):
        return ["the highest rating cannot be below the lowest"]
    if not isinstance(offer.get("kinds", []), list) or not set(offer.get("kinds", [])) <= KINDS.keys():
        return ["unknown kind of player"]
    if offer.get("trade") not in (None, *TRADE):
        return ["unknown choice of tradeable players"]
    if not _whole(offer.get("variety", POOL_SIZE), offer["cards"], MAX_POOL):
        return [f"it draws from {offer['cards']} to {MAX_POOL} different players"]
    if squad.available() and (there := len(pool(offer))) < offer["cards"]:
        return [f"only {there} players fit, and it holds {offer['cards']}"]
    return []


def _price_problems(offer: dict) -> list:
    prices = [offer]
    if "second" in offer:
        if not isinstance(offer["second"], dict) or set(offer["second"]) != {"currency", "price"}:
            return ["a second price is a currency and an amount"]
        prices.append(offer["second"])
    found = []
    if any(p.get("currency") not in CURRENCIES for p in prices):
        found.append(f"a price must be in {' or '.join(CURRENCIES.values())}")
    elif len({p["currency"] for p in prices}) != len(prices):
        found.append("the two prices must be in different currencies")
    if not all(_whole(p.get("price"), 1, 2**31 - 1) for p in prices):
        found.append("a price must be a whole number above zero")
    return found


def _content_problems(offer: dict) -> list:
    entries = offer.get("contents", [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) and set(e) == {"item", "amount"}
                                                and _whole(e["amount"], 1, 2**31 - 1) for e in entries):
        return ["each thing besides players is an item and its amount"]
    names = [e["item"] for e in entries]
    found = ["an item is listed twice"] if len(set(names)) != len(names) else []
    if squad.available():
        found += [f"unknown item {n}" for n in names if n not in BALANCES and n not in currencies.items()]
    return found


def problems(doc: dict) -> list:
    """What is wrong with the contents of the file, in words (nothing if it can be used)."""
    if not isinstance(doc.get("categories"), list) or not doc["categories"]:
        return ["the store needs at least one category"]
    found, seen_categories, seen = [], set(), set()
    slots = len(packs.spare())
    for category in doc["categories"]:
        label = f"store category {category.get('title') or category.get('id')}"
        if not _whole(category.get("id"), 1, 9999) or category["id"] in seen_categories:
            found.append(f"{label}: the id must be a number used once")
        seen_categories.add(category.get("id"))
        if not category.get("title"):
            found.append(f"{label}: it needs a title")
        if not category.get("offers"):
            found.append(f"{label}: it needs a pack on sale")
        for offer in category.get("offers", []):
            name = f"pack {offer.get('title') or offer.get('id')}"
            if not _whole(offer.get("id"), FIRST_ID, FIRST_ID + 998) or offer["id"] in seen:
                found.append(f"{name}: the id must be a number from {FIRST_ID} used once")
            elif squad.available() and offer["id"] - FIRST_ID >= slots:
                found.append(f"{name}: the store can hold at most {slots} packs")
            seen.add(offer.get("id"))
            for key in ("title", "description"):
                if not offer.get(key):
                    found.append(f"{name}: it needs a {key}")
            if offer.get("tile") not in TILES:
                found.append(f"{name}: unknown store picture")
            if offer.get("art") not in ART:
                found.append(f"{name}: unknown pack picture")
            found += [f"{name}: {p}" for p in
                      _price_problems(offer) + _player_problems(offer) + _content_problems(offer)]
    return found


def dump(doc: dict) -> str:
    """The file's text: one line to an offer, so that edits show well in a diff."""
    out = []
    for category in doc["categories"]:
        head = ", ".join(f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}"
                         for k, v in category.items() if k != "offers")
        lines = ",\n".join("    " + json.dumps(o, ensure_ascii=False) for o in category["offers"])
        out.append(f'  {{{head},\n   "offers": [\n{lines}\n   ]}}')
    return '{\n "categories": [\n' + ",\n".join(out) + "\n ]\n}\n"


def save(doc: dict):
    """Write the file, if it can be used; otherwise ValueError with what is wrong."""
    if wrong := problems(doc):
        raise ValueError("\n".join(wrong))
    FILE.write_text(dump(doc))
    _cache.clear()


def kind_of(card_type: int, team: int) -> str:
    """Which of KINDS a card is."""
    if team == squad.ICONS:
        return "icon"
    return ("bronze", "silver", "gold", "elite", "master")[min(card_type, 4)]


def fitting(offer: dict) -> list:
    """The cards a pack that filters can give: the best fitting one of each player."""
    db = sqlite3.connect(f"file:{squad.mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    # Players numbered from 500000 have no card picture to fetch.
    rows = db.execute("SELECT id, cardType, teamId, tags FROM playerCards WHERE ovr BETWEEN ? AND ? "
                      "AND id % 1000000 < 500000 ORDER BY ovr DESC, id",
                      (offer["min_rating"], offer.get("max_rating", 200))).fetchall()
    db.close()
    kinds, trade, players = offer.get("kinds"), offer.get("trade"), {}
    for card, card_type, team, tags in rows:
        if kinds and kind_of(card_type, team) not in kinds:
            continue
        if trade and trade != TRADE["no_auction" in (tags or "").split("|")]:
            continue
        players.setdefault(card % 1000000, card)        # ids end in the player's own number
    return list(players.values())


def pool(offer: dict) -> list:
    """The card definitions a pack (as the file has it) draws from. A pack that
    filters draws from `variety` of the fitting ones, spread over the ratings, the
    same every time (so that tools/gather_content.py publishes their pictures)."""
    if offer["players"] != "filter":
        return list(offer["chosen"]) if offer["players"] == "chosen" else []
    cards, size = fitting(offer), offer.get("variety", POOL_SIZE)
    step = max(len(cards) / size, 1)
    return [cards[int(n * step)] for n in range(min(size, len(cards)))]


def _item(offer: Offer, known: dict) -> bytes:
    pack = offer.pack
    reward = (rpc.integer(1, pack.id) + rpc.integer(2, 1) + rpc.blob(3, offer.description)
              + rpc.blob(4, offer.description) + rpc.integer(5, offer.id))
    price, *second = (rpc.integer(1, known[currency]) + rpc.integer(2, amount) for currency, amount in offer.prices)
    second = rpc.group(11, second[0]) if second else b""
    return (rpc.blob(1, pack.name) + rpc.blob(2, offer.title) + rpc.blob(3, offer.description) + rpc.integer(4, 1)
            + rpc.integer(6, 0) + rpc.group(10, reward) + second + rpc.group(13, rpc.integer(1, 1) + rpc.group(2, price))
            + rpc.integer(14, 0) + rpc.blob(15, offer.tile)
            + b"".join(rpc.integer(flag, 0) for flag in (16, 17, 18)) + rpc.integer(99, offer.id))


def listing() -> bytes:
    known = currencies.ids()
    out = b""
    for order, (title, listed) in enumerate(categories(), 1):
        items = b"".join(rpc.group(5, _item(offer, known)) for offer in listed)
        out += rpc.group(1, rpc.blob(1, title) + rpc.blob(2, title) + rpc.integer(3, order) + rpc.integer(4, 0)
                         + items + rpc.blob(9, STORE_TYPE) + rpc.blob(10, listed[0].currency))
    # The store page lists only items it has a CompletableObjectUserData for:
    # {1 id, 2 completion count}.
    bought = b"".join(rpc.group(2, rpc.integer(1, offer.id) + rpc.integer(2, 0)) for offer in offers())
    return rpc.group(1, out) + bought + rpc.integer(3, 0)


def custom_items() -> bytes:
    """game/store/get_config_custom_items: a StoresView with nothing in it. The
    client crashes on one without a config."""
    return rpc.group(1, b"") + rpc.integer(3, 0)


def draw(offer: Offer) -> list:
    """The player cards of a newly bought pack, no card twice in one. The manager
    may have some already: those are further copies."""
    return random.sample(pool(offer.record), offer.cards) if offer.cards else []


def buy(ident: int, which: int = 0):
    """Sell an offer for its price number `which`; None for one not on sale at it.
    A manager who cannot pay is neither charged nor given anything."""
    offer = next((offer for offer in offers() if offer.id == ident), None)
    if not offer or which >= len(offer.prices):
        return None
    cards = draw(offer)
    if users.pay(*offer.prices[which]):
        for card in cards:
            users.grant(card)
        users.receive(offer.amounts)
        notifications.queue(notifications.CAMPAIGN_REWARD, offer.id, offer.amounts, pack=offer.pack.id, cards=cards)
        notifications.level_up()
    return b""
