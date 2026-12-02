import notifications
import rpc
import users
from . import register
from .base import COMPONENTS, PREVIEWS, Card, Component, Field, NodeType


@register
class Player(NodeType):
    """A player card to claim, shown beside the node."""
    name = "player"
    label = "Player card"
    icon = "PLAYER"
    stanza_type = 6             # the reward panel with its Claim button
    fields = (Field("card", "Reward card", default=10223334, widget="card"),
              Field("card_x", "Card x", optional=True, hidden=True),
              Field("card_y", "Card y", optional=True, hidden=True))

    def check(self, node):
        if ("card_x" in node) != ("card_y" in node):
            return ["card_x and card_y go together"]
        return []

    def stanza_state(self, node, unlocked, done):
        # 12 isRewardClaimed, 13 isClaimable, 25 the rewards-database entry its panel lists
        return (rpc.integer(12, int(done)) + rpc.integer(13, int(unlocked and not done))
                + rpc.integer(25, PREVIEWS + node["id"]))

    def components(self, node):
        if "card_x" not in node:
            return []
        return [Component(COMPONENTS + node["id"], f"card_{node['id']}", node["card_x"], node["card_y"],
                          "component_PLAYERCARDPREVIEW", {"playerID": node["card"], "itemSize": 1, "scale": 1.4})]

    def rewards(self, node):
        return [Card(node["card"])]

    def cards(self, node):
        return [node["card"]]

    def claim(self, placed):
        node, won = placed.node, users.won()
        if placed.unlocked(won) and node["id"] not in won:
            users.grant(node["card"])
            users.complete(node["id"])
            notifications.queue(notifications.CAMPAIGN_REWARD, node["id"], {}, card=node["card"])

    def reset(self, node):
        users.revoke(node["card"])
