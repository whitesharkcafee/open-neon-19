"""A pack to claim: any mix of player cards, coins, points, gems and Training XP items.

The file lists its contents: {"card": <card id>} or {"item": <currency name>,
"amount": <n>}. Claiming it adds them to the account and sends them as a reward in
the event's card pack, which the client opens (notifications.py, packs.py).

Beside the node a player card is shown, as beside a player node: "picture" names it,
else it is the first player in the pack, else PICTURE; picture_x and picture_y say
where, else it stands where OFFSET puts it from the node.
"""
import currencies
import notifications
import packs
import rpc
import squad
import users
from . import register
from .base import COMPONENTS, PREVIEWS, Card, Component, Currency, Field, NodeType

BALANCES = ("COIN", "CASH", "CASHGEM", "XP")    # besides the items (currencies.items)
PICTURE = 10223334                      # shown for a pack without players
OFFSET = (-91, -246)


@register
class Pack(NodeType):
    name = "pack"
    label = "Pack"
    icon = "PLAYER"
    stanza_type = 6             # the reward panel with its Claim button
    fields = (Field("contents", "In the pack", type="list", widget="contents",
                    default=[{"item": "TRAINING_XP_1000", "amount": 5}]),
              Field("picture", "Player shown beside the pack", widget="card", optional=True),
              Field("picture_x", "Picture x", optional=True, hidden=True),
              Field("picture_y", "Picture y", optional=True, hidden=True))

    def check(self, node):
        if ("picture_x" in node) != ("picture_y" in node):
            return ["picture_x and picture_y go together"]
        entries = node.get("contents")
        if not isinstance(entries, list) or not entries:
            return ["a pack needs something in it"]
        known = set(currencies.items()) | set(BALANCES) if squad.available() else None
        found, seen = [], set()
        for entry in entries:
            keys = set(entry) if isinstance(entry, dict) else set()
            if keys not in ({"card"}, {"item", "amount"}):
                found.append("each thing in a pack is a card, or an item and its amount")
                continue
            number = entry.get("card", entry.get("amount"))
            if not isinstance(number, int) or isinstance(number, bool) or number < 1:
                found.append("card ids and amounts must be whole numbers above zero")
            if "item" in entry and known is not None and entry["item"] not in known:
                found.append(f"unknown item {entry['item']}")
            what = entry.get("card", entry.get("item"))
            if what in seen:
                found.append(f"{what} is in the pack twice")
            seen.add(what)
        return found

    def amounts(self, node) -> dict:
        return {e["item"]: e["amount"] for e in node["contents"] if "item" in e}

    def players(self, node) -> list:
        """The player cards in the pack."""
        return [e["card"] for e in node["contents"] if "card" in e]

    def picture(self, node) -> int:
        return node.get("picture") or next(iter(self.players(node)), PICTURE)

    def cards(self, node):
        return list(dict.fromkeys(self.players(node) + [self.picture(node)]))

    def components(self, node):
        x, y = (node.get(f"picture_{axis}", max(0, node[axis] + by)) for axis, by in zip("xy", OFFSET))
        return [Component(COMPONENTS + node["id"], f"card_{node['id']}", x, y, "component_PLAYERCARDPREVIEW",
                          {"playerID": self.picture(node), "itemSize": 1, "scale": 1.4})]

    def rewards(self, node):
        return ([Card(card) for card in self.players(node)]
                + [Currency(name, amount) for name, amount in self.amounts(node).items()])

    def stanza_state(self, node, unlocked, done):
        # 12 isRewardClaimed, 13 isClaimable, 25 the rewards-database entry its panel lists
        return (rpc.integer(12, int(done)) + rpc.integer(13, int(unlocked and not done))
                + rpc.integer(25, PREVIEWS + node["id"]))

    def claim(self, placed):
        node, won = placed.node, users.won()
        if placed.unlocked(won) and node["id"] not in won:
            cards = self.players(node)
            for card in cards:
                users.grant(card)
            users.receive(self.amounts(node))
            users.complete(node["id"])
            notifications.queue(notifications.CAMPAIGN_REWARD, node["id"], self.amounts(node),
                                pack=packs.get(placed.event["pack"]).id, cards=cards)
            notifications.level_up()

    def reset(self, node):
        """Takes the cards back; what was paid in coins and items stays."""
        for card in self.players(node):
            users.revoke(card)
