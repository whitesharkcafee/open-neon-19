"""A skill drill from the released game (shooting, dribbling, ...), played on the map.

The drill is one of the released data's skillgames_* files; the engine takes it from
MatchState 43, DrillState {2 attemptsComplete, 3 attemptsSuccessful, 4 result,
8 drillType, 9 drillResourceName, 10 lineupSlotsList}, and loads
tgfiles/skillgames/<name> for this match type. What the panel asks (the objective)
and pays comes from the season of the released data the node names (seasons.py and
tools/gather_content.py): one season per node.
"""
import matches
import notifications
import packs
import rpc
import users
from . import register
from .base import Currency, Field, NodeType, SeasonSpec

SUCCESS = 2         # DrillState.result of a drill that was won
LAST_SLOT = 27      # the positions of the field: 0 keeper ... 27 left wing


class DrillPlay(matches.Play):
    def __init__(self, placed, request):
        super().__init__(placed, request)
        self.slots = sorted(position for _, position, _, _ in self.cards if position <= LAST_SLOT)

    def reply(self, progress=(0, 0, 0)) -> bytes:
        node = self.placed.node
        done, successful, result = progress
        drill = (rpc.integer(2, done) + rpc.integer(3, successful) + rpc.integer(8, 0)
                 + rpc.blob(9, node["drill"] + ".tg"))
        if result:
            drill += rpc.integer(4, result)
        drill += b"".join(rpc.integer(10, slot) for slot in self.slots)
        # ScenarioSettings {1 scenarioType, 2 timeRemainingInHalf, 3 restartHalf,
        # 4 homeRestarts, 5 restartType, 6 overtimeFormat}
        # A campaign's match starts with both lineups (PlayCallNode), except one whose
        # scenarioType is the PlayType "DRILL".
        scenario = rpc.blob(1, "DRILL") + b"".join(
            rpc.integer(n, v) for n, v in ((2, 0), (3, 0), (4, 1), (5, 0), (6, 0)))
        # A won drill ends the match: MatchState 19 homeScore and 42 result.
        outcome = rpc.integer(19, 1) + rpc.integer(42, matches.HOME_WIN) if result == SUCCESS else b""
        return self.message(node["opponent"], matches.SKILL_GAME, scenario, rpc.group(43, drill), outcome)

    def update(self, report):
        if 4 not in report:                 # no DrillState
            return self.reply()
        progress = dict(report[4])
        if progress.get(4) == SUCCESS and not self.paid:
            self.paid = True            # the client may report the win again
            self.pay()
        return self.reply(tuple(progress.get(n, 0) for n in (2, 3, 4)))

    def pay(self):
        node = self.placed.node
        users.complete(node["id"])
        users.reward(node["coins"], node["xp"])
        paid = Drill.payout(node)
        notifications.queue(notifications.SEASON_MATCH_WON, matches.MATCH, paid)      # the results screen
        notifications.queue(notifications.CAMPAIGN_REWARD, node["id"], paid,
                            pack=packs.get(self.placed.event["pack"]).id, later=True)
        notifications.level_up(later=True)


@register
class Drill(NodeType):
    name = "drill"
    label = "Drill"
    icon = "CONE"
    stanza_type = 2             # the event panel, for the season that typeRef names
    fields = (Field("drill", "Drill (what is played)", "text", default="tutorial_shooting", widget="drill"),
              Field("season", "Objective", default=None, widget="goal"),
              Field("scenario", "Scenario", hidden=True),
              Field("energy", "Energy cost", default=1, group="cost"),
              Field("opponent", "Opponent team id", default=242, group="cost"),
              Field("coins", "Coins", default=3000, group="pay"),
              Field("xp", "XP", default=3, group="pay"))
    # game/season describes one objective per season (seasons.py).
    unique = ("season",)

    def check(self, node):
        return [] if str(node.get("drill", "")).replace("_", "").isalnum() else ["choose a drill"]

    def stanza_head(self, node):
        # 6 and 7 name the season; 29 the lineups that may play it (squad.py: ours is 1)
        return rpc.integer(6, node["season"]) + rpc.blob(7, str(node["season"])) + rpc.integer(29, 1)

    @staticmethod
    def payout(node) -> dict:
        """{currency name: amount} won, in the order the results show."""
        return {"XP": node["xp"], "COIN": node["coins"]}

    def rewards(self, node):
        return [Currency(name, node[key]) for name, key in (("COIN", "coins"), ("XP", "xp")) if node[key]]

    def season(self, node):
        return node["season"]

    def season_spec(self, node):
        return SeasonSpec(node["season"], node["scenario"], node["energy"], node["coins"], node["xp"])

    def start(self, placed, request):
        users.spend(placed.node["energy"])
        return matches.begin(DrillPlay(placed, request))
