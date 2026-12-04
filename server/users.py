"""The managers who play on this server, kept in server/users.db (not in git).

The server has one account so far: everyone reaching it signs in as the same
persona (see responses/), so there is one row.

Reply to game/user/load: com.ea.fifa.generated.user.User
    1 id, 2 createdTimeSeconds, 10 name, 16 userLogoId, 20 teamId, 70 uniform,
    21-24 team ratings (overall, attack, midfield, defence), 50 coins, 51 cash,
    52 energy now, 53 staminaCap, 54 staminaStart (when the running refill began),
    55 staminaRefillTime (seconds), 56 staminaRefillAmount, 57 xp, 59 currenciesList (currencies.py), 60 level,
    120 allowedInRTPVP
Request of game/user/name/set: 1 userName
Reply to game/tutorial/get: com.playfish.kiwi.model.tutorial.UserTutorial
    4 forcedFlowTutorialVersion, 5 completedForcedFlowTutorial
Reply to game/unlockkey/getallkeys: com.ea.fuel.model.unlockkey.UnlockKeyList
    1 unlockKeyList: UnlockKey {1 id, 9 grantTime (ms)}
"""
import contextlib
import sqlite3
import time
from pathlib import Path

import currencies
import levels
import rpc

DATABASE = Path(__file__).resolve().parent / "users.db"
ACCOUNT = 1
TEAM = 1            # the club a new manager plays as: the released data has none for team 0
# What a manager may change of the club's looks, and what a new one has: the club,
# the logo (1, the game's own) and the club whose kits are worn (0, the club's).
LOOKS = {"team": TEAM, "logo": 1, "uniform": 0}
# A manager's cards are numbered: the starting squad's 1 to STARTERS (squad.pick,
# one per position), then those won, each copy under a number of its own.
STARTERS = 11
# The highest rating training may take a card to: the client calls a card maxed at
# the highest PLAYER_LEVELING_UNLOCK_OVR_<rating> key it holds
# (PlayerLevelingService.hasOvrBeenUnlocked).
TRAINING_CAP = 120
# The client counts its introduction as over once it holds this key: the setting
# unlock_key_whitelist_prefix_tutorial (data/settings.json) and a name of its own
# (TutorialService.isIntroFlowCompleted). Until then it marks the news read without
# showing them.
INTRO_DONE = "W_TUT_IntroFlowCompletedKey"
# What is open to a new account, by the keys the client locks it with: menu tiles,
# training, My Team's Back (the screen ignores it until the player-swap tutorial is
# done), and chemistry (ChemistryService.isChemistryUnlocked: the feature's key opens it
# once the lineup scores any, the finished tutorial's key opens it regardless).
UNLOCKED = (INTRO_DONE, "W_TUT_UNLOCK_MYTEAM", "W_TUT_UNLOCK_STORE", "FEATURE_AUCTION_KEY", "W_TUT_UNLOCK_INBOX",
            "FEATURE_CHEMISTRY", "chemistry_tutorial_complete",
            f"PLAYER_LEVELING_UNLOCK_OVR_{TRAINING_CAP}", "W_TUT_ENABLETRAINING",
            "W_TUT_SWAP_COMPLETEDPLAYERSWAP")
# What a new account has, as screenshots of the original show it.
NEW = {"name": "", "coins": 32000, "cash": 154, "gems": 0, "stamina": 60, "xp": 12, "level": 1, "rating": 53}


def columns(db, table: str) -> set:
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}


def number_cards(db):
    """Bring a database from when a manager could hold only one copy of a card, and
    cards and training went by the card's definition, to numbered cards. The cards
    keep the numbers they had."""
    if "number" in columns(db, "cards"):
        return
    held = [(row["user"], row["definition"]) for row in db.execute("SELECT * FROM cards ORDER BY rowid")]
    numbered, last = [], {}
    for user, definition in held:
        last[user] = last.get(user, STARTERS) + 1
        numbered.append((user, last[user], definition))
    trained = db.execute("SELECT * FROM training").fetchall()
    starters = {}
    if trained:
        import squad                    # which imports this module
        starters = {definition: n for n, (_, definition, _) in enumerate(squad.pick(), 1)}
    numbers = {(user, definition): n for user, n, definition in numbered}
    moved = [(row["user"], n, row["xp"], row["level"], row["fed"]) for row in trained
             if (n := numbers.get((row["user"], row["definition"]), starters.get(row["definition"])))]
    db.execute("DROP TABLE cards")
    db.execute("DROP TABLE training")
    db.execute("CREATE TABLE cards (user INTEGER NOT NULL, number INTEGER NOT NULL, "
               "definition INTEGER NOT NULL, PRIMARY KEY (user, number))")
    db.execute("CREATE TABLE training (user INTEGER NOT NULL, card INTEGER NOT NULL, xp INTEGER NOT NULL, "
               "level INTEGER NOT NULL, fed INTEGER NOT NULL, PRIMARY KEY (user, card))")
    db.executemany("INSERT INTO cards VALUES (?, ?, ?)", numbered)
    db.executemany("INSERT INTO training VALUES (?, ?, ?, ?, ?)", moved)


@contextlib.contextmanager
def database():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, created INTEGER NOT NULL, "
                       "name TEXT NOT NULL, coins INTEGER NOT NULL, cash INTEGER NOT NULL, "
                       "stamina INTEGER NOT NULL, xp INTEGER NOT NULL, level INTEGER NOT NULL, "
                       "rating INTEGER NOT NULL, gems INTEGER NOT NULL DEFAULT 0)")
            if "gems" not in columns(db, "users"):
                db.execute("ALTER TABLE users ADD COLUMN gems INTEGER NOT NULL DEFAULT 0")
            # Cards the manager has moved from the slot they were dealt to.
            db.execute("CREATE TABLE IF NOT EXISTS slots (user INTEGER NOT NULL, card INTEGER NOT NULL, "
                       "position INTEGER NOT NULL, PRIMARY KEY (user, card))")
            db.execute("CREATE TABLE IF NOT EXISTS stanzas (user INTEGER NOT NULL, stanza INTEGER NOT NULL, "
                       "PRIMARY KEY (user, stanza))")      # campaign nodes the manager has won
            # Player cards rewards have added to the starting squad.
            db.execute("CREATE TABLE IF NOT EXISTS cards (user INTEGER NOT NULL, number INTEGER NOT NULL, "
                       "definition INTEGER NOT NULL, PRIMARY KEY (user, number))")
            # Training XP items held, and how far cards have been trained; a card
            # spent on training another is marked fed and is gone from the roster.
            db.execute("CREATE TABLE IF NOT EXISTS items (user INTEGER NOT NULL, name TEXT NOT NULL, "
                       "amount INTEGER NOT NULL, PRIMARY KEY (user, name))")
            db.execute("CREATE TABLE IF NOT EXISTS training (user INTEGER NOT NULL, card INTEGER NOT NULL, "
                       "xp INTEGER NOT NULL, level INTEGER NOT NULL, fed INTEGER NOT NULL, "
                       "PRIMARY KEY (user, card))")
            # When the energy of a manager short of the cap last began to refill.
            db.execute("CREATE TABLE IF NOT EXISTS refills (user INTEGER PRIMARY KEY, since INTEGER NOT NULL)")
            for what, value in LOOKS.items():       # how the club looks (club.py)
                if what not in columns(db, "users"):
                    db.execute(f"ALTER TABLE users ADD COLUMN {what} INTEGER NOT NULL DEFAULT {value}")
            db.execute("CREATE TABLE IF NOT EXISTS preferences (user INTEGER PRIMARY KEY, data BLOB NOT NULL)")
            # The transfer market (market.py): what is on it, who bid, and what the
            # manager has been told but not collected.
            db.execute("CREATE TABLE IF NOT EXISTS auctions (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "seller INTEGER NOT NULL, name TEXT NOT NULL, definition INTEGER NOT NULL, "
                       "start INTEGER NOT NULL, buy INTEGER NOT NULL, ends INTEGER NOT NULL, "
                       "duration INTEGER NOT NULL, status INTEGER NOT NULL, worth INTEGER NOT NULL, "
                       "acts INTEGER, xp INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 1)")
            db.execute("CREATE TABLE IF NOT EXISTS bids (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "auction INTEGER NOT NULL, user INTEGER NOT NULL, name TEXT NOT NULL, "
                       "amount INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS mail (id INTEGER PRIMARY KEY, kind INTEGER NOT NULL, "
                       "auction INTEGER NOT NULL, coins INTEGER NOT NULL, sent INTEGER NOT NULL)")
            number_cards(db)
            db.execute(f"INSERT OR IGNORE INTO users (id, created, {', '.join(NEW)}) "
                       f"VALUES (?, ?, {', '.join('?' * len(NEW))})", (ACCOUNT, int(time.time()), *NEW.values()))
            yield db
    finally:
        db.close()


def set_name(payload: bytes) -> bytes:
    name = dict(rpc.decode(payload)[0]).get(1, b"").decode("utf-8", "replace")
    if name:
        with database() as db:
            db.execute("UPDATE users SET name = ? WHERE id = ?", (name, ACCOUNT))
    return b""


def choose(what: str, value: int):
    """Change one of LOOKS."""
    assert what in LOOKS
    with database() as db:
        db.execute(f"UPDATE users SET {what} = ? WHERE id = ?", (value, ACCOUNT))


def team() -> int:
    """The club the manager plays as."""
    with database() as db:
        return db.execute("SELECT team FROM users WHERE id = ?", (ACCOUNT,)).fetchone()[0]


def preferences() -> bytes:
    """The game's preferences as it last saved them; empty if it never has."""
    with database() as db:
        row = db.execute("SELECT data FROM preferences WHERE user = ?", (ACCOUNT,)).fetchone()
    return row["data"] if row else b""


def set_preferences(data: bytes):
    with database() as db:
        db.execute("INSERT OR REPLACE INTO preferences VALUES (?, ?)", (ACCOUNT, data))


def positions() -> dict:
    """{card: slot position} for the cards that have been moved."""
    with database() as db:
        rows = db.execute("SELECT card, position FROM slots WHERE user = ?", (ACCOUNT,)).fetchall()
    return {row["card"]: row["position"] for row in rows}


def move(cards: dict):
    """Remember the new slot position of each card in {card: position}."""
    with database() as db:
        db.executemany("INSERT OR REPLACE INTO slots (user, card, position) VALUES (?, ?, ?)",
                       [(ACCOUNT, card, position) for card, position in cards.items()])


def won() -> set:
    """The campaign nodes the manager has completed."""
    with database() as db:
        return {row["stanza"] for row in db.execute("SELECT stanza FROM stanzas WHERE user = ?", (ACCOUNT,))}


def complete(stanza: int):
    with database() as db:
        db.execute("INSERT OR IGNORE INTO stanzas (user, stanza) VALUES (?, ?)", (ACCOUNT, stanza))


def forget(stanza: int):
    """Make a node unwon again."""
    with database() as db:
        db.execute("DELETE FROM stanzas WHERE user = ? AND stanza = ?", (ACCOUNT, stanza))


def won_cards() -> list:
    """[(card number, definition)] of the cards won, oldest first."""
    with database() as db:
        rows = db.execute("SELECT number, definition FROM cards WHERE user = ? ORDER BY number",
                          (ACCOUNT,)).fetchall()
    return [(row["number"], row["definition"]) for row in rows]


def cards() -> list:
    """The definitions of the cards won, oldest first; one for each copy."""
    return [definition for _, definition in won_cards()]


def grant(definition: int) -> int:
    """Give a copy of a card; return its number."""
    with database() as db:
        last = db.execute("SELECT MAX(number) FROM cards WHERE user = ?", (ACCOUNT,)).fetchone()[0]
        number = (last or STARTERS) + 1
        db.execute("INSERT INTO cards VALUES (?, ?, ?)", (ACCOUNT, number, definition))
    return number


def revoke(definition: int):
    """Take back the newest copy of a card, one not yet spent on training if there is."""
    with database() as db:
        row = db.execute("SELECT c.number FROM cards c LEFT JOIN training t ON t.user = c.user AND t.card = c.number "
                         "WHERE c.user = ? AND c.definition = ? ORDER BY IFNULL(t.fed, 0), c.number DESC",
                         (ACCOUNT, definition)).fetchone()
        if row:
            db.execute("DELETE FROM cards WHERE user = ? AND number = ?", (ACCOUNT, row["number"]))
            for table in ("training", "slots"):     # its number may be given out again
                db.execute(f"DELETE FROM {table} WHERE user = ? AND card = ?", (ACCOUNT, row["number"]))


def discard(number: int):
    """A card leaves the manager's roster; its number is not used again."""
    xp, level, _ = trained().get(number, (0, 1, False))
    with database() as db:
        db.execute("INSERT OR REPLACE INTO training VALUES (?, ?, ?, ?, 1)", (ACCOUNT, number, xp, level))


def restore(definition: int, xp: int, level: int) -> int:
    """Give back a card with the training it had; return its (new) number."""
    number = grant(definition)
    with database() as db:
        db.execute("INSERT OR REPLACE INTO training VALUES (?, ?, ?, ?, 0)", (ACCOUNT, number, xp, level))
    return number


def balance(currency: str) -> int:
    with database() as db:
        return db.execute(f"SELECT {currencies.BALANCES[currency]} FROM users WHERE id = ?",
                          (ACCOUNT,)).fetchone()[0]


def trained() -> dict:
    """{card number: (xp, level, fed)} of the cards training has touched."""
    with database() as db:
        rows = db.execute("SELECT * FROM training WHERE user = ?", (ACCOUNT,)).fetchall()
    return {row["card"]: (row["xp"], row["level"], bool(row["fed"])) for row in rows}


def items() -> dict:
    """{item name: amount} held."""
    with database() as db:
        rows = db.execute("SELECT name, amount FROM items WHERE user = ? AND amount > 0", (ACCOUNT,)).fetchall()
    return {row["name"]: row["amount"] for row in rows}


def receive(amounts: dict):
    """Add {currency name: amount}: a balance of the account, its XP, or items."""
    with database() as db:
        for name, amount in amounts.items():
            column = "xp" if name == "XP" else currencies.BALANCES.get(name)
            if column:
                db.execute(f"UPDATE users SET {column} = {column} + ? WHERE id = ?", (amount, ACCOUNT))
            else:
                db.execute("INSERT INTO items VALUES (?, ?, ?) ON CONFLICT (user, name) "
                           "DO UPDATE SET amount = amount + excluded.amount", (ACCOUNT, name, amount))


def train(number: int, xp: int, level: int, coins: int, spent: dict, fed: list) -> bool:
    """Record a training: the card's new xp and level, paid for with coins, items
    {name: amount} and cards (numbers). False, changing nothing, if the
    manager does not hold that much."""
    class Short(Exception):
        pass

    try:
        with database() as db:
            paid = db.execute("UPDATE users SET coins = coins - ? WHERE id = ? AND coins >= ?",
                              (coins, ACCOUNT, coins)).rowcount
            for name, amount in spent.items():
                paid &= db.execute("UPDATE items SET amount = amount - ? WHERE user = ? AND name = ? "
                                   "AND amount >= ?", (amount, ACCOUNT, name, amount)).rowcount
            if not paid:
                raise Short
            db.execute("INSERT OR REPLACE INTO training VALUES (?, ?, ?, ?, 0)", (ACCOUNT, number, xp, level))
            db.executemany("INSERT OR REPLACE INTO training VALUES (?, ?, 0, 1, 1)",
                           [(ACCOUNT, card) for card in fed])
    except Short:
        return False
    return True


def rate(rating: int):
    """The team rating the top bar shows."""
    with database() as db:
        db.execute("UPDATE users SET rating = ? WHERE id = ?", (rating, ACCOUNT))


def refill(db) -> int:
    """Bring the energy up to date; return when the running refill began."""
    now = int(time.time())
    user = db.execute("SELECT stamina, level FROM users WHERE id = ?", (ACCOUNT,)).fetchone()
    energy, cap = user["stamina"], levels.energy_cap(user["level"])
    row = db.execute("SELECT since FROM refills WHERE user = ?", (ACCOUNT,)).fetchone()
    since = row["since"] if row else now
    if energy < cap:
        steps = (now - since) // currencies.REFILL_SECONDS
        energy = min(cap, energy + steps * currencies.REFILL_AMOUNT)
        since += steps * currencies.REFILL_SECONDS
    if energy >= cap:
        since = now
    db.execute("UPDATE users SET stamina = ? WHERE id = ?", (energy, ACCOUNT))
    db.execute("INSERT OR REPLACE INTO refills (user, since) VALUES (?, ?)", (ACCOUNT, since))
    return since


def spend(energy: int):
    with database() as db:
        refill(db)
        db.execute("UPDATE users SET stamina = MAX(stamina - ?, 0) WHERE id = ?", (energy, ACCOUNT))


def reward(coins: int, xp: int):
    with database() as db:
        db.execute("UPDATE users SET coins = coins + ?, xp = xp + ? WHERE id = ?", (coins, xp, ACCOUNT))


def advance():
    """Raise the manager to the level their XP has reached: (the level they were,
    the level they are now), or None if there is no new one."""
    with database() as db:
        refill(db)              # up to now, under the old cap
        user = db.execute("SELECT xp, level FROM users WHERE id = ?", (ACCOUNT,)).fetchone()
        reached = levels.level_for(user["xp"])
        if reached <= user["level"] or not db.execute(
                "UPDATE users SET level = ? WHERE id = ? AND level = ?",
                (reached, ACCOUNT, user["level"])).rowcount:
            return None
    return user["level"], reached


def pay(currency: str, amount: int) -> bool:
    """Take a price off a balance (currencies.py names it), if it holds that much."""
    column = currencies.BALANCES[currency]
    with database() as db:
        return db.execute(f"UPDATE users SET {column} = {column} - ? WHERE id = ? AND {column} >= ?",
                          (amount, ACCOUNT, amount)).rowcount == 1


def load() -> bytes:
    with database() as db:
        since = refill(db)
        user = db.execute("SELECT * FROM users WHERE id = ?", (ACCOUNT,)).fetchone()
    # Without its id the client takes a match's absent opponent, user 0, for the manager.
    out = rpc.integer(1, ACCOUNT) + rpc.integer(2, user["created"])
    if user["name"]:                    # without one the client asks for it
        out += rpc.blob(10, user["name"])
    for number, value in ((16, user["logo"]), (20, user["team"]), (21, user["rating"]), (22, user["rating"]), (23, user["rating"]),
                          (24, user["rating"]), (50, user["coins"]), (51, user["cash"]),
                          (52, user["stamina"]), (53, levels.energy_cap(user["level"])), (54, since),
                          (55, currencies.REFILL_SECONDS), (56, currencies.REFILL_AMOUNT), (57, user["xp"]), (60, user["level"]),
                          (70, user["uniform"]),
                          (120, 1)):          # every device may play Head to Head
        out += rpc.integer(number, value)
    return out + currencies.values(user, items())


def tutorial() -> bytes:
    """The first-run tutorial leads into a match, which cannot be played yet:
    report it as done, so the menu opens up."""
    return rpc.integer(4, 100) + rpc.integer(5, 1)


def unlock_keys() -> bytes:
    granted = int(time.time() * 1000)
    return b"".join(rpc.group(1, rpc.blob(1, key) + rpc.integer(9, granted)) for key in UNLOCKED)
