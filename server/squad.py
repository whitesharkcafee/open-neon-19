"""A new manager's squad, from the original player database in the local mirror.

Reply to game/user/roster: com.ea.fifa.generated.player.RosterLineup
    1 roster: Roster {1 cardList: PlayerCard, 2 nextPlayerCardId}
    2 lineup: Lineup        3 lineups: Lineups {1 lineupsList, 2 nextLineupId, 3 activeLineupsList}
    PlayerCard   1 id, 2 cardDefId, 4 xp, 5 level, 6 rank, 7 isLocked,
                 15 chemistry (see chemistry)
    Lineup       1 slotList: LineupSlot, 2-5 team/att/mid/def rating, 9 total, 10 lineupId,
                 11 name, 12 category, 13 gameplanId, 20 chemistryScore
    LineupSlot   1 type, 2 card        ActiveLineup   1 type, 2 lineupId
game/team/swapLineupSlots/<slot>/<slot>/<lineup id> replies with a RosterLineup too.
"""
import sqlite3
from pathlib import Path

import rpc
import users

# The player database the client is served: its cards name valid chemistry groups.
SERVED = Path(__file__).resolve().parent / "content" / "13" / "res" / "db_PLAYER_BASE"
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


def listed() -> set:
    """The names of the resources the original manifest lists."""
    db = sqlite3.connect(f"file:{MIRROR / 'fm19.sqlite'}?mode=ro", uri=True)
    names = {name for name, in db.execute("SELECT name FROM resources")}
    db.close()
    return names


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


# proto_CHEMISTRY's names for the client's position numbers, in their order.
SLOT_NAMES = ("GK SW RWB RB RCB CB LCB LB LWB RDM CDM LDM RM RCM CM LCM LM RAM CAM LAM "
              "RF CF LF RW RS ST LS LW").split()


TEAM_CHEMISTRY = 120    # the most a lineup has (ChemistryConfigDef 8 maxTeamChemistryScore)
ICONS = 112658          # the "club" of every Icon
# ChemistryConfigDef 11 clubWildcard, 12 leagueWildcard: a link with such a card
# counts as sharing it (ChemistryService.checkForChemistryWildcard, either end, with
# the chemistry_wildcard_enabled setting). The 2018 rules set neither.
WILDCARDS = (11, 12)


def definitions(wanted) -> dict:
    """{card definition id: (club, league, nation, chemistry group)}"""
    db = sqlite3.connect(f"file:{SERVED}?mode=ro", uri=True)
    found = {}
    for ident in wanted:
        team, nation, data = db.execute("SELECT teamId, nationality, data FROM playerCards WHERE id = ?",
                                        (ident,)).fetchone()
        fields = dict(rpc.decode(data)[0])
        found[ident] = (team, fields.get(26), nation, fields[33])
    db.close()
    return found


def rules() -> dict:
    """{chemistry group: ChemistryConfigDef fields}: 1 id, 2 club, 3 league and 4
    nation value a card gives each linked card that shares it, 7 the most a card takes."""
    listed = rpc.decode(mirrored("proto_CHEMISTRY_CONFIG").read_bytes())[0]
    return {dict(entry)[1]: entry for _, entry in listed if 1 in dict(entry)}


def links() -> list:
    """[(position, position)] of the linked slots in our formation (proto_CHEMISTRY)."""
    number = {name: n for n, name in enumerate(SLOT_NAMES)}
    for _, formation in rpc.decode(mirrored("proto_CHEMISTRY").read_bytes())[0]:
        if dict(formation).get(1) == FORMATION:
            return [tuple(number[dict(link)[end].decode().split("_")[1]] for end in (1, 2))
                    for n, link in formation if n == 2]
    return []


def scores(cards: list) -> dict:
    """{card number: [club, league, nation score]}: what each card of the lineup
    takes from the cards linked to it."""
    if not SERVED.is_file():
        return {}
    cards = [c for c in cards if c[1] != BENCHED]
    about = definitions({c[2] for c in cards})
    values = {group: dict(entry) for group, entry in rules().items()}
    at = {position: (number, about[definition]) for number, position, definition, _ in cards}
    out = {number: [0, 0, 0] for number, *_ in cards}
    for first, second in links():
        if first in at and second in at:
            for (number, mine), (_, other) in ((at[first], at[second]), (at[second], at[first])):
                for kind in range(3):                   # club, league, nation
                    wild = kind < len(WILDCARDS) and ICONS in (mine[0], other[0])
                    if wild or mine[kind] == other[kind]:
                        out[number][kind] += values[other[3]].get(2 + kind, 0)
    return out


def total(number: int, definition: int, taken: dict) -> int:
    most = dict(rules()[definitions([definition])[definition][3]]).get(7, 0)
    return min(sum(taken.get(number, ())), most)


def chemistry(number: int, definition: int, taken: dict) -> bytes:
    """A card's ChemistryCharacteristics: 1-3 club, league and nation score, 4 program
    score, 5 total, 6 the rules of its group. Without this record the client cannot
    draw the lineup's links."""
    team, _, _, group = definitions([definition])[definition]
    config = b"".join(rpc.blob(n, v) if n == 1 else rpc.integer(n, v) for n, v in rules()[group])
    config += rpc.integer(8, TEAM_CHEMISTRY)
    if team == ICONS:
        config += b"".join(rpc.integer(n, 1) for n in WILDCARDS)
    club, league, nation = taken.get(number, (0, 0, 0))
    return (b"".join(rpc.integer(n, v) for n, v in enumerate((club, league, nation, 0), 1))
            + rpc.integer(5, total(number, definition, taken)) + rpc.group(6, config))


def card(number: int, definition: int, taken: dict = {}) -> bytes:
    xp, level, _ = users.trained().get(number, (0, 1, False))
    out = (rpc.integer(1, number) + rpc.integer(2, shown(definition, level)) + rpc.integer(4, xp) + rpc.integer(5, level)
           + rpc.integer(6, 0) + rpc.integer(7, 0))
    return out + (rpc.group(15, chemistry(number, definition, taken)) if SERVED.is_file() else b"")


# A card's background and colours follow its rating, in the card layouts
# (tools/gather_content.py, tier_fronts). An Icon's picture is its whole card and is
# its definition's: an elite Icon rated MASTER_RATING is shown as another definition
# of it, which gather_content.py publishes with the master picture. Such a
# definition's id keeps the player's number and trades the leading millions
# (MASTERS), which no card uses. It must stay under 19500000: the client looks any
# higher id up in another database.
ELITE, MASTER_RATING = 3, 90
MASTERS = {10: 14, 19: 13}


def tier_id(definition: int):
    """The id of an Icon's master definition, or None where it can have none."""
    millions, player = divmod(definition, 1000000)
    return MASTERS[millions] * 1000000 + player if millions in MASTERS else None


def is_tier_id(definition: int) -> bool:
    return definition // 1000000 in MASTERS.values()


def shown(definition: int, level: int) -> int:
    """The definition the client is given for a card of this level."""
    if level <= 1 or not SERVED.is_file():
        return definition
    db = sqlite3.connect(f"file:{SERVED}?mode=ro", uri=True)
    own = db.execute("SELECT ovr FROM playerCards WHERE id = ?", (definition,)).fetchone()
    other = tier_id(definition)
    found = definition
    if own and own[0] + level - 1 >= MASTER_RATING and db.execute(
            "SELECT 1 FROM playerCards WHERE id = ?", (other,)).fetchone():
        found = other
    db.close()
    return found


BENCHED = -1            # the position of a card in no slot of the lineup


def owned() -> list:
    """[(card number, position, card definition id, rating)] of every card: the
    starting eleven, then the ones won (benched until the manager fields them)."""
    moved = users.positions()
    cards = [(n, position, definition, rating) for n, (position, definition, rating) in enumerate(pick(), 1)]
    if won := users.won_cards():
        db = sqlite3.connect(f"file:{mirrored('proto_PLAYERS')}?mode=ro", uri=True)
        cards += [(n, BENCHED, definition,
                   db.execute("SELECT ovr FROM playerCards WHERE id = ?", (definition,)).fetchone()[0])
                  for n, definition in won]
        db.close()
    trained = users.trained()
    # A card fed to another is gone. A level is a rating point (PlayerLevelingService.getOvr).
    found = []
    for n, position, definition, rating in cards:
        _, level, fed = trained.get(n, (0, 1, False))
        if not fed:
            found.append((n, moved.get(n, position), definition, rating + level - 1))
    return found


def squad() -> list:
    """The cards in the lineup, as the manager has arranged them (see owned)."""
    return [c for c in owned() if c[1] != BENCHED]


# A team's cards are numbered from here, clear of the manager's own.
TEAM_CARDS = 900000


def team_squad(team: int) -> list:
    """The eleven a team of the database fields in our formation, as squad() lists
    the manager's: its best base cards, each in his own position where the team has
    someone for it, else in his line. Empty for a team short of players."""
    db = sqlite3.connect(f"file:{mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    rows = db.execute("SELECT id, position, ovr, tags FROM playerCards WHERE teamId = ?", (team,)).fetchall()
    db.close()
    rows.sort(key=lambda r: ("BASEITEM" not in (r[3] or "").split("|"), -r[2], r[0]))
    chosen, players = {}, set()         # {slot: (card definition, rating)}
    for fits in (lambda slot, plays: plays == PLAYS.get(slot, slot),
                 lambda slot, plays: line(slot) == line(plays),
                 lambda slot, plays: slot and plays):       # anyone but a keeper, outfield
        for slot in POSITIONS:
            found = None if slot in chosen else next(
                (r for r in rows if r[0] % 1000000 not in players and fits(slot, r[1])), None)
            if found:
                chosen[slot] = found[0], found[2]
                players.add(found[0] % 1000000)
    if len(chosen) < len(POSITIONS):
        return []
    return [(TEAM_CARDS + slot, slot, *chosen[slot]) for slot in POSITIONS]


def lineup(cards: list) -> bytes:
    def average(low, high):
        ratings = [r for _, p, _, r in cards if low <= p <= high]
        return round(sum(ratings) / len(ratings)) if ratings else 0

    taken = scores(cards)
    out = b"".join(rpc.group(1, rpc.integer(1, position) + rpc.group(2, card(n, definition, taken)))
                   for n, position, definition, _ in sorted(cards, key=lambda c: c[1]))
    overall = average(0, 27)
    for number, value in ((2, overall), (3, average(20, 27)), (4, average(9, 19)), (5, average(0, 8)),
                          (9, overall), (10, 1)):
        out += rpc.integer(number, value)
    if taken:
        out += rpc.integer(20, min(sum(total(n, definition, taken) for n, _, definition, _ in cards),
                                   TEAM_CHEMISTRY))
    return out + rpc.blob(11, "My Team") + rpc.integer(12, 0) + rpc.integer(13, gameplan())


def lineups(cards: list) -> bytes:
    return rpc.group(1, lineup(cards)) + rpc.integer(2, 2) + rpc.group(3, rpc.integer(1, 0) + rpc.integer(2, 1))


def roster_lineup() -> bytes:
    every, cards = owned(), squad()
    taken = scores(cards)
    roster = b"".join(rpc.group(1, card(n, definition, taken)) for n, _, definition, _ in every)
    roster += rpc.integer(2, max([users.STARTERS, *(n for n, _ in users.won_cards())]) + 1)
    return rpc.group(1, roster) + rpc.group(2, lineup(cards)) + rpc.group(3, lineups(cards))


def opened(definition: int) -> bytes:
    """game/card/open/<card definition>: the card won (the newest copy of it), as a
    bare PlayerCard, which the client adds to its roster and reveals
    (UserService._onOpenCardComplete casts the reply to that class). Nothing for a
    card not won."""
    copies = [n for n, won in users.won_cards() if won == definition]
    return card(copies[-1], definition) if copies else None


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


def line(position: int) -> int:
    """0 keeper, 1 defence, 2 midfield, 3 attack: the lines lineup() rates."""
    return 0 if position == 0 else 1 if position <= 8 else 2 if position <= 19 else 3


def apply_best() -> bytes:
    """game/team/lineup/<lineup>/applyBestLineup: field the highest rated cards of
    each line, no player twice, each in its own position where the line has it. A line
    short of cards keeps who it had. The reply is a RosterLineup: without one the
    client crashes."""
    every = owned()
    db = sqlite3.connect(f"file:{mirrored('proto_PLAYERS')}?mode=ro", uri=True)
    plays = {definition: db.execute("SELECT position FROM playerCards WHERE id = ?",
                                    (definition,)).fetchone()[0] for _, _, definition, _ in every}
    db.close()
    chosen, players = [], set()
    free = {n: sum(line(p) == n for p in POSITIONS) for n in range(4)}
    # Highest rating first; between equals, whoever is already fielded.
    for card_ in sorted(every, key=lambda c: (-c[3], c[1] == BENCHED, c[0])):
        _, _, definition, _ = card_
        where = line(plays[definition])
        if free[where] and definition % 1000000 not in players:
            chosen.append(card_)
            players.add(definition % 1000000)
            free[where] -= 1
    best = {}                           # {slot: card number}
    # Own position first, then the slot already held, then any left in the line.
    for fits in (lambda slot, c: PLAYS.get(slot, slot) == plays[c[2]] and c[1] == slot,
                 lambda slot, c: PLAYS.get(slot, slot) == plays[c[2]],
                 lambda slot, c: c[1] == slot,
                 lambda slot, c: line(slot) == line(plays[c[2]])):
        for c in chosen:
            for slot in POSITIONS:
                if (c[0] not in best.values() and slot not in best
                        and line(slot) == line(plays[c[2]]) and fits(slot, c)):
                    best[slot] = c[0]
    for number, position, definition, _ in every:
        if position != BENCHED and position not in best and definition % 1000000 not in players:
            best[position] = number
            players.add(definition % 1000000)
    slots = {number: slot for slot, number in best.items()}
    users.move({n: slots.get(n, BENCHED) for n, position, _, _ in every if slots.get(n, BENCHED) != position})
    return roster_lineup()


def refreshed() -> bytes:
    """game/team/refreshBestLineups/<lineup>: the manager's Lineups. From an empty
    reply the client takes an account with no lineup, and crashes."""
    return lineups(squad())
