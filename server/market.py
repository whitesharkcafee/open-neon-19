"""The transfer market.

This server has one manager, so everyone else on the market is a trader of ours:
they keep it stocked, bid, outbid the manager up to what a card is worth to them,
and buy what the manager lists if its price is worth it to them. Auctions run on
the clock; what has happened meanwhile is worked out when anything next asks.

content/market.json: listings (how many the traders keep up), cards (which they
sell, as a store pack's filter: min_rating, max_rating, variety), price (what a card
is worth: at_50, and growth for each rating point), durations (minutes) and
traders (their names). tools/fetch_portraits.py and tools/gather_content.py need to
run again after cards changes.

Calls (messages of com.playfish.kiwi.model.auction):
    game/auction/search, get/mybids, get/mylistings
        AuctionSearchRequest {1 page, from 1, 2 paramsList {1 key, 2 value}}
        -> AuctionSearchResponse {1 page, 2 totalPages, 3 results: AuctionList {1 auctionsList}}
    game/auction/get/mybiddetails, mylistingdetails
        GetAuctionsRequest {1 auctionIdList} -> AuctionList
    game/auction/bid    AuctionBidRequest {1 auctionId, 2 bidAmount}
        -> AuctionBidResponse {1 auction, 2 userCurrencyBalance}
    game/auction/buy    AuctionBuyRequest {1 auctionId}
        -> AuctionBuyResponse {1 auction, 2 userCurrencyBalance, 3 userTeamCard}
    game/auction/sell   AuctionSellRequest {1 startPrice, 2 buyNowPrice, 3 duration
        (milliseconds), 4 userCardId, 5 item} -> Auction
    game/auction/get/suggestedPrice  {1 itemIdList}
        -> SuggestedPriceList {1 SuggestedPrice {1 itemId, 2 startPrice, 3 buyNowPrice}}
    Auction {1 id, 2 endTime (ms), 3 sellerUserId, 4 sellerName, 5 startPrice,
        6 buyNowPrice, 7 item {1 cardId}, 8 status, 9 bidsList (the highest last)
        {1 userId, 2 userName, 3 bidAmount, 5 bidId, 6 itemId}, 10 bidCount,
        11 durationMinutes}

What becomes of an auction reaches the manager as a notification (3 typeRefId: the
auction, 21 auction), and is collected by marking it read: the card won or unsold,
the price of a card sold less the fee, or the coins of a bid that was beaten.
"""
import json
import random
import sqlite3
import threading
import time
from pathlib import Path

import currencies
import notifications
import rpc
import squad
import store
import users

FILE = Path(__file__).resolve().parent.parent / "content" / "market.json"
SETTINGS = Path(__file__).resolve().parent / "data" / "settings.json"
ACTIVE, ENDED, SOLD = 0, 1, 2                           # AuctionStatus
OUTBID, WON, SOLD_MAIL, EXPIRED = 0x1001, 0x1002, 0x1006, 0x1007        # NotificationType
TRADERS = 5000000                                       # their user ids start here
PAGE = 20
MOST = 99999999                                         # xml_AUCTION's highest price
LONGEST = 7 * 24 * 60                                   # minutes; the client cannot count far ahead
delivered = set()                                       # mail the running client has
lock = threading.RLock()


def config() -> dict:
    return json.loads(FILE.read_text())


def fee() -> float:
    return float(json.loads(SETTINGS.read_text())["auction_seller_fee"])


def pool() -> list:
    """The card definitions the traders sell."""
    return store.pool({"players": "filter", "trade": "tradeable", **config()["cards"]})


def ratings(definitions) -> dict:
    """{card definition: (rating, position, club, nation)}"""
    db = sqlite3.connect(f"file:{squad.mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    found = {}
    for ident in set(definitions):
        row = db.execute("SELECT ovr, position, teamId, nationality FROM playerCards WHERE id = ?",
                         (ident,)).fetchone()
        if row:
            found[ident] = tuple(row)
    db.close()
    return found


def rounded(price: float) -> int:
    """A price as people write one: two figures."""
    price = int(min(max(price, 100), MOST))
    step = 10 ** max(len(str(price)) - 2, 1)
    return round(price / step) * step


def value(rating: int) -> int:
    price = config()["price"]
    return rounded(price["at_50"] * price["growth"] ** (rating - 50))


def raised(amount: int) -> int:
    """What a trader bids over `amount`."""
    return rounded(amount + max(amount * 0.08, 50))


# --- the clock --------------------------------------------------------------------

def _bids(db, auction: int) -> list:
    return db.execute("SELECT * FROM bids WHERE auction = ? ORDER BY amount, id", (auction,)).fetchall()


def _place(db, auction: int, user: int, name: str, amount: int):
    db.execute("INSERT INTO bids (auction, user, name, amount) VALUES (?, ?, ?, ?)", (auction, user, name, amount))


def _trader() -> tuple:
    names = config()["traders"]
    number = random.randrange(len(names))
    return TRADERS + number, names[number]


def _tell(db, kind: int, auction: int, coins: int, now: int):
    db.execute("INSERT INTO mail VALUES (?, ?, ?, ?, ?)", (notifications.new_id(), kind, auction, coins, now))


def _act(db, row, now: int):
    """A trader looks at an auction, at the time it set itself to."""
    when, bids = row["acts"], _bids(db, row["id"])
    top = bids[-1] if bids else None
    amount = raised(top["amount"]) if top else row["start"]
    mine = row["seller"] == users.ACCOUNT
    if mine and row["buy"] <= row["worth"]:
        _place(db, row["id"], *_trader(), row["buy"])
        _close(db, row, now)
        return
    again = None
    if amount <= row["worth"] and amount < row["buy"] and (mine or top and top["user"] == users.ACCOUNT):
        _place(db, row["id"], *_trader(), amount)
        if top and top["user"] == users.ACCOUNT:
            _tell(db, OUTBID, row["id"], top["amount"], now)
        elif mine:
            again = when + random.randint(30, 600) * 1000
    db.execute("UPDATE auctions SET acts = ? WHERE id = ?", (again, row["id"]))


def _close(db, row, now: int):
    """End an auction: sold to the highest bidder, if there is one."""
    bids = _bids(db, row["id"])
    status = SOLD if bids else ENDED
    db.execute("UPDATE auctions SET status = ?, acts = NULL, ends = MIN(ends, ?) WHERE id = ?",
               (status, now * 1000, row["id"]))
    if row["seller"] == users.ACCOUNT:
        if bids:
            _tell(db, SOLD_MAIL, row["id"], int(bids[-1]["amount"] * (1 - fee())), now)
        else:
            _tell(db, EXPIRED, row["id"], 0, now)
    elif bids and bids[-1]["user"] == users.ACCOUNT:
        _tell(db, WON, row["id"], 0, now)


def _stock(db, now: int):
    """Keep the traders' listings up to their number."""
    short = config()["listings"] - db.execute(
        "SELECT COUNT(*) FROM auctions WHERE status = ? AND seller != ?", (ACTIVE, users.ACCOUNT)).fetchone()[0]
    if short <= 0:
        return
    cards = pool()
    if not cards:
        return
    chosen = random.choices(cards, k=short)
    about = ratings(chosen)
    empty = short > config()["listings"] // 2          # a new market: some are well under way
    for definition in chosen:
        worth = value(about[definition][0])
        duration = random.choice(config()["durations"])
        left = random.randint(120, duration * 60) if empty else duration * 60
        start = rounded(worth * random.uniform(0.6, 0.9))
        buy = max(rounded(worth * random.uniform(0.95, 1.4)), raised(start))
        seller, name = _trader()
        number = db.execute(
            "INSERT INTO auctions (seller, name, definition, start, buy, ends, duration, status, worth) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (seller, name, definition, start, buy, (now + left) * 1000, duration, ACTIVE,
             int(worth * random.uniform(0.7, 1.15)))).lastrowid
        if random.random() < 0.3:
            _place(db, number, *_trader(), start)


def advance():
    """Bring the market up to now."""
    now = int(time.time())
    with lock, users.database() as db:
        for row in db.execute("SELECT * FROM auctions WHERE status = ? AND (acts <= ? OR ends <= ?)",
                              (ACTIVE, now * 1000, now * 1000)).fetchall():
            while row["status"] == ACTIVE and row["acts"] is not None and row["acts"] <= min(now * 1000, row["ends"]):
                _act(db, row, row["acts"] // 1000)
                row = db.execute("SELECT * FROM auctions WHERE id = ?", (row["id"],)).fetchone()
            if row["status"] == ACTIVE and row["ends"] <= now * 1000:
                _close(db, row, row["ends"] // 1000)
        # Over and nothing left to collect: gone.
        db.execute("DELETE FROM auctions WHERE status != ? AND ends < ? AND id NOT IN (SELECT auction FROM mail)",
                   (ACTIVE, (now - 600) * 1000))
        db.execute("DELETE FROM bids WHERE auction NOT IN (SELECT id FROM auctions)")
        _stock(db, now)


# --- what the client reads --------------------------------------------------------

def _record(db, row) -> bytes:
    """An Auction."""
    shown = squad.shown(row["definition"], row["level"])
    bids = _bids(db, row["id"])
    out = (rpc.integer(1, row["id"]) + rpc.integer(2, row["ends"]) + rpc.integer(3, row["seller"])
           + rpc.blob(4, row["name"]) + rpc.integer(5, row["start"]) + rpc.integer(6, row["buy"])
           + rpc.group(7, rpc.integer(1, shown)) + rpc.integer(8, row["status"]))
    for bid in bids:
        out += rpc.group(9, rpc.integer(1, bid["user"]) + rpc.blob(2, bid["name"]) + rpc.integer(3, bid["amount"])
                         + rpc.integer(5, bid["id"]) + rpc.integer(6, shown))
    return out + rpc.integer(10, len(bids)) + rpc.integer(11, row["duration"])


def _row(db, number: int):
    return db.execute("SELECT * FROM auctions WHERE id = ?", (number,)).fetchone()


def request(payload: bytes):
    """(page, {key: value}) of an AuctionSearchRequest."""
    page, wanted = 1, {}
    for number, content in rpc.decode(payload)[0] if payload else []:
        if number == 1 and isinstance(content, int):
            page = max(content, 1)
        elif number == 2:
            entry = dict(content)
            wanted[entry.get(1, b"").decode()] = entry.get(2, b"").decode("utf-8", "replace")
    return page, wanted


def _numbers(text: str) -> set:
    return {int(part) for part in text.split("|") if part.strip().lstrip("-").isdigit()}


def fits(row, about: tuple, wanted: dict) -> bool:
    """Whether an auction is one the search's filters ask for. A filter this does
    not know, or whose value is not in numbers, leaves everything in."""
    rating, position, club, nation = about
    top = row["top"] or row["start"]
    for key, low, high in (("rating", rating, rating), ("buyNowPrice", row["buy"], row["buy"]),
                           ("bidPrice", top, top)):
        if (least := _numbers(wanted.get(f"{key}Min", ""))) and low < min(least):
            return False
        if (most := _numbers(wanted.get(f"{key}Max", ""))) and 0 < max(most) < high:
            return False
    for key, own in (("position", position), ("team", club), ("nation", nation), ("sellerId", row["seller"])):
        if (any_of := _numbers(wanted.get(key, ""))) and own not in any_of:
            return False
    return True


def _page(db, rows: list, page: int) -> bytes:
    pages = max((len(rows) + PAGE - 1) // PAGE, 1)
    listed = b"".join(rpc.group(1, _record(db, row)) for row in rows[(page - 1) * PAGE:page * PAGE])
    return rpc.integer(1, page) + rpc.integer(2, pages) + rpc.group(3, listed)


def search(payload: bytes) -> bytes:
    advance()
    page, wanted = request(payload)
    print(f"market search, page {page}: {wanted}")
    with lock, users.database() as db:
        rows = db.execute("SELECT a.*, (SELECT MAX(amount) FROM bids WHERE auction = a.id) AS top FROM auctions a "
                          "WHERE status = ? AND seller != ? ORDER BY ends, id", (ACTIVE, users.ACCOUNT)).fetchall()
        about = ratings(row["definition"] for row in rows)
        return _page(db, [row for row in rows if fits(row, about[row["definition"]], wanted)], page)


def my_bids(payload: bytes) -> bytes:
    """The auctions the manager has bid on that are running or have something to collect."""
    advance()
    with lock, users.database() as db:
        rows = db.execute("SELECT * FROM auctions WHERE id IN (SELECT auction FROM bids WHERE user = ?) "
                          "AND (status = ? OR id IN (SELECT auction FROM mail)) ORDER BY ends, id",
                          (users.ACCOUNT, ACTIVE)).fetchall()
        return _page(db, rows, request(payload)[0])


def my_listings(payload: bytes) -> bytes:
    advance()
    with lock, users.database() as db:
        rows = db.execute("SELECT * FROM auctions WHERE seller = ? AND (status = ? OR id IN "
                          "(SELECT auction FROM mail)) ORDER BY ends, id", (users.ACCOUNT, ACTIVE)).fetchall()
        return _page(db, rows, request(payload)[0])


def details(payload: bytes) -> bytes:
    advance()
    wanted = [v for n, v in rpc.decode(payload)[0] if n == 1] if payload else []
    with lock, users.database() as db:
        return b"".join(rpc.group(1, _record(db, row)) for n in wanted if (row := _row(db, n)))


def suggested(payload: bytes) -> bytes:
    wanted = [v for n, v in rpc.decode(payload)[0] if n == 1] if payload else []
    about = ratings(wanted)
    out = b""
    for ident in wanted:
        if ident in about:
            worth = value(about[ident][0])
            out += rpc.group(1, rpc.integer(1, ident) + rpc.integer(2, rounded(worth * 0.75)) + rpc.integer(3, worth))
    return out


# --- what the manager does --------------------------------------------------------

def _balance() -> bytes:
    return rpc.integer(2, users.balance("COIN"))


def bid(payload: bytes) -> bytes:
    """A bid takes its coins at once. Refused (the reply is the balance alone) if
    the auction is over, the amount does not beat it, or the coins are short."""
    asked = dict(rpc.decode(payload)[0])
    number, amount = asked.get(1, 0), asked.get(2, 0)
    advance()
    with lock:
        with users.database() as db:
            row = _row(db, number)
            if not row or row["status"] != ACTIVE or row["seller"] == users.ACCOUNT:
                return _balance()
            bids = _bids(db, number)
        top = bids[-1] if bids else None
        if amount < row["start"] or top and amount <= top["amount"]:
            return _balance()
        if amount >= row["buy"]:
            return _purchase(row)
        # Raising one's own bid costs the difference.
        held = top["amount"] if top and top["user"] == users.ACCOUNT else 0
        if not users.pay("COIN", amount - held):
            return _balance()
        now = int(time.time())
        with users.database() as db:
            _place(db, number, users.ACCOUNT, _manager(db), amount)
            soon = now * 1000 + random.randint(5000, 120000)
            db.execute("UPDATE auctions SET acts = ? WHERE id = ?", (min(soon, row["ends"] - 1000), number))
            return rpc.group(1, _record(db, _row(db, number))) + _balance_in(db)


def _manager(db) -> str:
    return db.execute("SELECT name FROM users WHERE id = ?", (users.ACCOUNT,)).fetchone()[0] or "Manager"


def _balance_in(db) -> bytes:
    return rpc.integer(2, db.execute("SELECT coins FROM users WHERE id = ?", (users.ACCOUNT,)).fetchone()[0])


def _purchase(row) -> bytes:
    """Buy a trader's card at its price: an AuctionBuyResponse."""
    with users.database() as db:
        bids = _bids(db, row["id"])
    held = bids[-1]["amount"] if bids and bids[-1]["user"] == users.ACCOUNT else 0
    if not users.pay("COIN", row["buy"] - held):
        return _balance()
    card = users.grant(row["definition"])
    with users.database() as db:
        _place(db, row["id"], users.ACCOUNT, _manager(db), row["buy"])
        db.execute("UPDATE auctions SET status = ?, acts = NULL, ends = ? WHERE id = ?",
                   (SOLD, int(time.time()) * 1000, row["id"]))
        sold = _record(db, _row(db, row["id"]))
    return rpc.group(1, sold) + _balance() + rpc.group(3, squad.card(card, row["definition"]))


def buy(payload: bytes) -> bytes:
    number = dict(rpc.decode(payload)[0]).get(1, 0)
    advance()
    with lock:
        with users.database() as db:
            row = _row(db, number)
        if not row or row["status"] != ACTIVE or row["seller"] == users.ACCOUNT:
            return _balance()
        return _purchase(row)


def sell(payload: bytes) -> bytes:
    """List a card from the bench. It leaves the roster until the auction is over."""
    asked = dict(rpc.decode(payload)[0])
    price, card = asked.get(2, 0), asked.get(4, 0)
    minutes = min(max(asked.get(3, 0) // 60000, 1), LONGEST) if asked.get(3) else 60
    start = asked.get(1, 0) or price
    with lock:
        held = {n: (position, definition) for n, position, definition, _ in squad.owned()}
        if card not in held or held[card][0] != squad.BENCHED or not 0 < start <= price <= MOST:
            print(f"market: card {card} cannot be listed at {start}/{price}")
            return b""
        definition = held[card][1]
        xp, level, _ = users.trained().get(card, (0, 1, False))
        rating = ratings([definition])[definition][0] + level - 1
        now = int(time.time())
        ends = now + minutes * 60
        # What a trader would give for it, and when one comes by.
        worth = int(value(rating) * random.uniform(0.8, 1.25))
        acts = now + random.randint(20, max(min(minutes * 60 - 10, 900), 21))
        users.discard(card)
        with users.database() as db:
            number = db.execute(
                "INSERT INTO auctions (seller, name, definition, start, buy, ends, duration, status, worth, "
                "acts, xp, level) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (users.ACCOUNT, _manager(db), definition, start, price, ends * 1000, minutes, ACTIVE, worth,
                 acts * 1000, xp, level)).lastrowid
            return _record(db, _row(db, number))


# --- what the manager is told -----------------------------------------------------

def relaunched():
    """A client just started has none of the mail."""
    delivered.clear()


def deliver():
    """Queue the mail the client does not have yet (notifications.py)."""
    advance()
    with lock, users.database() as db:
        for mail in db.execute("SELECT * FROM mail ORDER BY id").fetchall():
            row = _row(db, mail["auction"])
            if mail["id"] in delivered or not row:
                continue
            delivered.add(mail["id"])
            notifications.pending.append(
                rpc.integer(1, mail["id"]) + rpc.integer(2, mail["kind"]) + rpc.integer(3, row["id"])
                + rpc.integer(6, mail["sent"]) + rpc.integer(7, mail["sent"] + 30 * 86400)
                + rpc.group(21, _record(db, row)))


def collect(ident: int):
    """Hand over what a piece of mail is about, once."""
    with lock:
        with users.database() as db:
            mail = db.execute("SELECT * FROM mail WHERE id = ?", (ident,)).fetchone()
            if not mail:
                return
            row = _row(db, mail["auction"])
            db.execute("DELETE FROM mail WHERE id = ?", (ident,))
        if mail["coins"]:
            users.receive({"COIN": mail["coins"]})
            notifications.paid()
        if mail["kind"] in (WON, EXPIRED) and row:
            users.restore(row["definition"], row["xp"], row["level"])
            notifications.queue(notifications.CAMPAIGN_REWARD, row["id"], {}, card=row["definition"])
