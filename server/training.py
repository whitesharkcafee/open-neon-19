"""Training a card: Training XP items and other cards raise its level, a rating
point each.

game/player_leveling/train/<card number>, with CardList {1 cardIdsList (cards fed
to it), 2 currenciesList: GenericCurrencyValue {1 currencyRef, 2 value} (items)};
the reply is the trained PlayerCard.

The numbers are the released game's (proto_PLAYERLEVELINGDATA), read as
PlayerLevelingService reads them:
    PlayerCardDef 4 position, 17 trainingMaterialXp, 18 and 19 the XP and cost
    matrices, 22 ranks, 25 rating
    a matrix: {1 name, 2 row: {1 base rating, 2 value per level}}; without one a
    card takes its position's (defaultPositionDefs 1 XP, 2 cost)
    level L is reached at XP row[L-2]; going from L to L+1 costs cost row[L-1] coins
    the ranks' rank 0 says the highest rating (2 maxOvr)
A card fed to another gives its material XP and the XP trained into it (assumed:
all of it), and takes a quarter of what that training cost off the price
(discountPercent).
"""
import sqlite3

import currencies
import rpc
import squad
import users


def signed(value: int) -> int:
    return value - (1 << 64) if value >= 1 << 63 else value


def currency_id(value: int) -> int:
    """A currency id as currencies.py has it. They are signed 32-bit numbers, and
    the client sends a negative one as its unsigned 32 bits."""
    value = signed(value)
    return value - (1 << 32) if 1 << 31 <= value < 1 << 32 else value


def _read(name: str, query: str, *values):
    db = sqlite3.connect(f"file:{squad.mirrored(name)}?mode=ro", uri=True)
    row = db.execute(query, values).fetchone()
    db.close()
    return row and row[0]


def _record(table: str, key: str, value: int):
    data = _read("proto_PLAYERLEVELINGDATA", f"SELECT data FROM {table} WHERE {key} = ?", value)
    return rpc.decode(data)[0] if data else None


class Card:
    """What training needs to know of a card definition."""

    def __init__(self, definition: int):
        fields = dict(rpc.decode(_read("proto_PLAYERS", "SELECT data FROM playerCards WHERE id = ?", definition))[0])
        self.position, self.rating = fields.get(4, 0), fields[25]
        self.xp_row, self.cost_row = (self._row(signed(fields.get(ref, 0)), which) for ref, which in ((18, 1), (19, 2)))
        ranks = _record("playerLevelingRanks", "id", signed(fields.get(22, 0)))
        highest = next((dict(r)[2] for n, r in ranks or [] if n == 2 and dict(r).get(1, 0) == 0), 100)
        highest = min(highest, users.TRAINING_CAP)
        self.max_level = max(1, min(highest + 1 - self.rating, len(self.xp_row) + 1))
        self.material = fields.get(17) or dict(_record("defaultXpLists", "ovr", self.rating) or []).get(2, 0)

    def _row(self, ref: int, which: int) -> list:
        if ref:
            matrix = _record("matrices", "id", ref)
        else:
            matrix = dict(_record("defaultPositionDefs", "position", self.position))[which]
        for number, row in matrix:
            if number == 2 and dict(row)[1] == str(self.rating).encode():
                return [value for n, value in row if n == 2]
        return []

    def threshold(self, level: int) -> int:
        """The XP at which a card reaches a level."""
        return self.xp_row[level - 2] if level > 1 else 0

    def level(self, xp: int, start: int = 1) -> int:
        level = start
        while level < self.max_level and self.threshold(level + 1) <= xp:
            level += 1
        return level

    def cost(self, low: int, high: int) -> int:
        return sum(self.cost_row[low - 1:high - 1])


def request(payload: bytes):
    """([card numbers fed], {currency id: amount}) of a CardList."""
    fed, spent = [], {}
    for number, value in rpc.decode(payload)[0] if payload else []:
        if number == 1 and isinstance(value, int):
            fed.append(value)
        elif number == 2:
            entry = dict(value)
            ref = currency_id(entry.get(1, 0))
            spent[ref] = spent.get(ref, 0) + entry.get(2, 0)
    return fed, spent


def train(number: int, payload: bytes):
    """Train a card; the reply is the card as it then is (unchanged if the request
    asks for what the manager does not have). None for a card not owned."""
    owned = {n: (position, definition) for n, position, definition, _ in squad.owned()}
    if number not in owned:
        return None
    definition = owned[number][1]
    fed, spent = request(payload)
    print(f"train card {number} ({definition}): cards {fed}, items {spent}")
    items = {ident: (name, worth) for name, (ident, worth, _) in currencies.items().items()}
    trained = users.trained()
    xp, level, _ = trained.get(number, (0, 1, False))
    card = Card(definition)
    # Only cards on the bench can be fed.
    usable = (all(n != number and n in owned and owned[n][0] == squad.BENCHED for n in fed)
              and len(set(fed)) == len(fed) and all(ref in items for ref in spent))
    if usable and (fed or spent) and level < card.max_level:
        gained, discount = sum(items[ref][1] * amount for ref, amount in spent.items()), 0
        for n in fed:
            material = Card(owned[n][1])
            its_xp, its_level, _ = trained.get(n, (0, 1, False))
            gained += material.material + its_xp
            discount += int(material.cost(1, its_level) * 0.25)
        total = min(xp + gained, max(xp, card.threshold(card.max_level)))
        reached = card.level(total, level)
        price = max(card.cost(level, reached) - discount, 0)
        if users.train(number, total, reached, price, {items[ref][0]: n for ref, n in spent.items()}, fed):
            users.rate(dict(rpc.decode(squad.lineup(squad.squad()))[0])[9])
        else:
            print("train: not enough coins or items")
    return squad.card(number, definition, squad.scores(squad.squad()))
