"""A new manager's squad, from the original player database in the local mirror.

Reply to game/user/roster: com.ea.fifa.generated.player.RosterLineup
    1 roster: Roster {1 cardList: PlayerCard, 2 nextPlayerCardId}
    2 lineup: Lineup        3 lineups: Lineups {1 lineupsList, 2 nextLineupId, 3 activeLineupsList}
    PlayerCard   1 id, 2 cardDefId, 4 xp, 5 level, 6 rank, 7 isLocked
    Lineup       1 slotList: LineupSlot, 2-5 team/att/mid/def rating, 9 total, 10 lineupId,
                 11 name, 12 category, 13 gameplanId
    LineupSlot   1 type, 2 card        ActiveLineup   1 type, 2 lineupId
game/team/swapLineupSlots/<slot>/<slot>/<lineup id> replies with a RosterLineup too.
"""
import sqlite3
from pathlib import Path

import rpc
import users

MIRROR = Path(__file__).resolve().parent.parent / "work" / "cdn2018"
FORMATION = 8                   # "4-3-3" in proto_FORMATIONS
# Its eleven positions (the client's position numbers: 0 keeper ... 27 left wing).
POSITIONS = (0, 3, 4, 6, 7, 13, 14, 15, 23, 25, 27)
# Cards are listed under the central position of the slots that come in pairs.
PLAYS = {1: 0, 4: 5, 6: 5, 9: 10, 11: 10, 13: 14, 15: 14, 17: 18, 19: 18, 24: 25, 26: 25}
RATING = 53                     # what a new account starts with in screenshots


def available() -> bool:
    """Whether the original content is mirrored: what needs it is answered only then."""
    return (MIRROR / "fm19.sqlite").is_file()


def mirrored(name: str) -> Path:
    """The mirrored file the original manifest lists under this resource name."""
    db = sqlite3.connect(f"file:{MIRROR / 'fm19.sqlite'}?mode=ro", uri=True)
    row = db.execute("SELECT src FROM resources WHERE name = ?", (name,)).fetchone()
    db.close()
    return MIRROR / "files" / row[0]


def gameplan() -> int:
    """The id of a gameplan played in our formation (0 if none is listed)."""
    fields = rpc.decode(mirrored("proto_GAMEPLANS").read_bytes())[0]
    plans = [dict(value) for number, value in fields if number == 1]
    return next((plan[1] for plan in plans if plan.get(3) == FORMATION), 0)


def pick() -> list:
    """[(position, card definition id, rating)], one per position, no player twice."""
    db = sqlite3.connect(f"file:{mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    chosen, players = [], set()
    for position in POSITIONS:
        rows = db.execute("SELECT id, ovr FROM playerCards WHERE position = ? "
                          "ORDER BY abs(ovr - ?), cardType, id", (PLAYS.get(position, position), RATING))
        card, rating = next((c, r) for c, r in rows if c % 1000000 not in players)
        players.add(card % 1000000)        # ids end in the player's own number
        chosen.append((position, card, rating))
    db.close()
    return chosen


def card(number: int, definition: int) -> bytes:
    return (rpc.integer(1, number) + rpc.integer(2, definition) + rpc.integer(4, 0) + rpc.integer(5, 1)
            + rpc.integer(6, 0) + rpc.integer(7, 0))


BENCHED = -1            # the position of a card in no slot of the lineup


def owned() -> list:
    """[(card number, position, card definition id, rating)] of every card: the
    starting eleven, then the ones won (benched until the manager fields them)."""
    moved = users.positions()
    cards = [(position, definition, rating) for position, definition, rating in pick()]
    if won := users.cards():
        db = sqlite3.connect(f"file:{mirrored('proto_PLAYERS')}?mode=ro", uri=True)
        cards += [(BENCHED, definition,
                   db.execute("SELECT ovr FROM playerCards WHERE id = ?", (definition,)).fetchone()[0])
                  for definition in won]
        db.close()
    return [(n, moved.get(n, position), definition, rating)
            for n, (position, definition, rating) in enumerate(cards, 1)]


def squad() -> list:
    """The cards in the lineup, as the manager has arranged them (see owned)."""
    return [c for c in owned() if c[1] != BENCHED]


def lineup(cards: list) -> bytes:
    def average(low, high):
        ratings = [r for _, p, _, r in cards if low <= p <= high]
        return round(sum(ratings) / len(ratings)) if ratings else 0

    out = b"".join(rpc.group(1, rpc.integer(1, position) + rpc.group(2, card(n, definition)))
                   for n, position, definition, _ in sorted(cards, key=lambda c: c[1]))
    overall = average(0, 27)
    for number, value in ((2, overall), (3, average(20, 27)), (4, average(9, 19)), (5, average(0, 8)),
                          (9, overall), (10, 1)):
        out += rpc.integer(number, value)
    return out + rpc.blob(11, "My Team") + rpc.integer(12, 0) + rpc.integer(13, gameplan())


def lineups(cards: list) -> bytes:
    return rpc.group(1, lineup(cards)) + rpc.integer(2, 2) + rpc.group(3, rpc.integer(1, 0) + rpc.integer(2, 1))


def roster_lineup() -> bytes:
    every, cards = owned(), squad()
    roster = b"".join(rpc.group(1, card(n, definition)) for n, _, definition, _ in every)
    roster += rpc.integer(2, len(every) + 1)
    return rpc.group(1, roster) + rpc.group(2, lineup(cards)) + rpc.group(3, lineups(cards))


def opened(definition: int) -> bytes:
    """game/card/open/<card definition>: the card won, as a bare PlayerCard, which
    the client adds to its roster and reveals (UserService._onOpenCardComplete casts
    the reply to that class). Nothing for a card not won."""
    won = users.cards()
    if definition not in won:
        return None
    number = len(pick()) + won.index(definition) + 1
    return card(number, definition)


def swap(first: int, second: int) -> bytes:
    """Exchange what is in two slots of the lineup (either may be empty)."""
    other = {first: second, second: first}
    users.move({n: other[position] for n, position, _, _ in squad() if position in other})
    return roster_lineup()


def replace(slot: int, number: int) -> bytes:
    """game/team/replaceCardOnLineup/<lineup>/<slot>/<card>: field a card. Whoever
    held the slot takes the card's old place, the bench if it came from there. The
    reply is a RosterLineup, which the client reads without checking for one."""
    places = {n: position for n, position, _, _ in owned()}
    if number in places:
        out = {n: places[number] for n, position in places.items() if position == slot and n != number}
        users.move(out | {number: slot})
    return roster_lineup()
