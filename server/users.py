"""The managers who play on this server, kept in server/users.db (not in git).

The server has one account so far: everyone reaching it signs in as the same
persona (see responses/), so there is one row.

Reply to game/user/load: com.ea.fifa.generated.user.User
    2 createdTimeSeconds, 10 name, 16 userLogoId, 20 teamId,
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
import rpc

DATABASE = Path(__file__).resolve().parent / "users.db"
ACCOUNT = 1
# Menu parts open to a new account, by the keys the menu layout locks them with:
# screenshots show My Team and the store unlocked, but the store tile
# (W_TUT_UNLOCK_STORE) crashes until the server can describe its offers.
UNLOCKED = ("W_TUT_UNLOCK_MYTEAM",)
# What a new account has, as screenshots of the original show it.
NEW = {"name": "", "coins": 32000, "cash": 154, "stamina": 60, "xp": 12, "level": 1, "rating": 53}


@contextlib.contextmanager
def database():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, created INTEGER NOT NULL, "
                       "name TEXT NOT NULL, coins INTEGER NOT NULL, cash INTEGER NOT NULL, "
                       "stamina INTEGER NOT NULL, xp INTEGER NOT NULL, level INTEGER NOT NULL, "
                       "rating INTEGER NOT NULL)")
            # Cards the manager has moved from the slot they were dealt to.
            db.execute("CREATE TABLE IF NOT EXISTS slots (user INTEGER NOT NULL, card INTEGER NOT NULL, "
                       "position INTEGER NOT NULL, PRIMARY KEY (user, card))")
            db.execute("CREATE TABLE IF NOT EXISTS stanzas (user INTEGER NOT NULL, stanza INTEGER NOT NULL, "
                       "PRIMARY KEY (user, stanza))")      # campaign nodes the manager has won
            # Player cards rewards have added to the starting squad.
            db.execute("CREATE TABLE IF NOT EXISTS cards (user INTEGER NOT NULL, definition INTEGER NOT NULL, "
                       "PRIMARY KEY (user, definition))")
            # When the energy of a manager short of the cap last began to refill.
            db.execute("CREATE TABLE IF NOT EXISTS refills (user INTEGER PRIMARY KEY, since INTEGER NOT NULL)")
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


def cards() -> list:
    """The definitions of the cards won, oldest first."""
    with database() as db:
        rows = db.execute("SELECT definition FROM cards WHERE user = ? ORDER BY rowid", (ACCOUNT,)).fetchall()
    return [row["definition"] for row in rows]


def grant(definition: int):
    with database() as db:
        db.execute("INSERT OR IGNORE INTO cards (user, definition) VALUES (?, ?)", (ACCOUNT, definition))


def revoke(definition: int):
    with database() as db:
        db.execute("DELETE FROM cards WHERE user = ? AND definition = ?", (ACCOUNT, definition))


def refill(db) -> int:
    """Bring the energy up to date; return when the running refill began."""
    now = int(time.time())
    energy = db.execute("SELECT stamina FROM users WHERE id = ?", (ACCOUNT,)).fetchone()["stamina"]
    row = db.execute("SELECT since FROM refills WHERE user = ?", (ACCOUNT,)).fetchone()
    since = row["since"] if row else now
    if energy < currencies.ENERGY_CAP:
        steps = (now - since) // currencies.REFILL_SECONDS
        energy = min(currencies.ENERGY_CAP, energy + steps * currencies.REFILL_AMOUNT)
        since += steps * currencies.REFILL_SECONDS
    if energy >= currencies.ENERGY_CAP:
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


def load() -> bytes:
    with database() as db:
        since = refill(db)
        user = db.execute("SELECT * FROM users WHERE id = ?", (ACCOUNT,)).fetchone()
    out = rpc.integer(2, user["created"])
    if user["name"]:                    # without one the client asks for it
        out += rpc.blob(10, user["name"])
    for number, value in ((16, 0), (20, 0), (21, user["rating"]), (22, user["rating"]), (23, user["rating"]),
                          (24, user["rating"]), (50, user["coins"]), (51, user["cash"]),
                          (52, user["stamina"]), (53, currencies.ENERGY_CAP), (54, since),
                          (55, currencies.REFILL_SECONDS), (56, currencies.REFILL_AMOUNT), (57, user["xp"]), (60, user["level"]),
                          (120, 1)):          # every device may play Head to Head
        out += rpc.integer(number, value)
    return out + currencies.values(user)


def tutorial() -> bytes:
    """The first-run tutorial leads into a match, which cannot be played yet:
    report it as done, so the menu opens up."""
    return rpc.integer(4, 100) + rpc.integer(5, 1)


def unlock_keys() -> bytes:
    granted = int(time.time() * 1000)
    return b"".join(rpc.group(1, rpc.blob(1, key) + rpc.integer(9, granted)) for key in UNLOCKED)
