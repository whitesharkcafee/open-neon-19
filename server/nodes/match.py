"""A full 11 v 11 match, played on the map.

What the panel asks ("Win the Match.") and pays comes from a season of the released
data, as for a drill (drill.py): one season per node. The released data has 16 for
matches, alike but for their preset opponent, so the editor takes a free one itself.

The panel (stanza type 1) shows the two sides, the score and the time left. They come
from a scenario and a challenge written for the node into the released data
(tools/gather_content.py: seasons), and the match starts the same way.

The match is a Match of type MATCH_TYPE whose settings are not a skill game's, against
the best eleven of the node's opponent (squad.team_squad). The
client reports it with MatchUpdateInfo 2 scrimState: ScrimState {2 half, 4 gameClock,
11 homeScore, 12 awayScore, ...}.
"""
import os

import matches
import rpc
import squad
import users
from . import register
from .base import Field, MatchStart, SeasonSpec
from .drill import Drill

# A campaign's match is type 3, as a drill (matches.SKILL_GAME), in a mode that is not a
# skill game's (1, 2, 4): the client then runs the campaign's start flow, with both
# lineups. Type 0 has no start flow; type 1 expects another manager as the opponent
# and crashes at their lineup.
MATCH_TYPE = int(os.environ.get("FM19_MATCH_TYPE", "3"))
MODE = int(os.environ.get("FM19_MATCH_MODE", "0"))
STANZA_TYPE = int(os.environ.get("FM19_MATCH_STANZA", "1"))
HALF_LENGTH = 45
SCENARIOS = 500000          # a node's scenario is this plus its id
# The engine's restart types, in the order assumed for ScenarioSettings.restartType.
RESTARTS = ("Kick-off", "Throw-in (defending)", "Throw-in (attacking)", "Free kick (defending)",
            "Free kick (attacking)", "Corner (left)", "Corner (right)", "Penalty", "Goal kick")


class MatchPlay(matches.Play):
    def opponents(self):
        return squad.team_squad(self.placed.node["opponent"])

    def reply(self, scrim=None) -> bytes:
        node, kind = self.placed.node, self.placed.kind
        value = lambda key: kind.value(node, key)
        now = {2: value("half"), 4: 0, 11: value("home_score"), 12: value("away_score")} | (scrim or {})
        # ScenarioSettings {1 scenarioType, 2 timeRemainingInHalf, 3 restartHalf,
        # 4 homeRestarts, 5 restartType, 6 overtimeFormat}. The client crashes as the
        # match starts without them.
        # The engine takes the score, half and time from these only for scenarioType "GAME".
        scenario = rpc.blob(1, "GAME") + b"".join(rpc.integer(n, v) for n, v in (
            (2, value("minutes")), (3, value("half")), (4, int(value("restart_by") == 0)),
            (5, value("restart")), (6, 0)))
        return self.message(node["opponent"], MATCH_TYPE, scenario, mode=MODE, half_length=HALF_LENGTH,
                            half=now[2], clock=now[4], outcome=rpc.integer(19, now[11]) + rpc.integer(20, now[12]))

    def update(self, report):
        scrim = report.get(2)
        if scrim is None:
            return self.reply()
        scrim = {k: v for k, v in scrim if not isinstance(v, list)}
        print("match report:", scrim, flush=True)
        return self.reply(scrim)


@register
class Match(Drill):
    name = "match"
    label = "Match (11 v 11)"
    icon = "MATCH"
    stanza_type = STANZA_TYPE
    # The client draws a campaign match's HUD as a drill's unless its challenge is of
    # type 4 (HUDNode).
    challenge_type = 4
    fields = (Field("season", "Season", default=None, widget="fixture", hidden=True),
              Field("scenario", "Scenario", hidden=True),
              Field("opponent", "Opponent", default=243, widget="team"),
              Field("rating", "Opponent OVR", default=60, optional=True, limits=(1, 150)),
              Field("home_score", "Your goals at the start", default=0, group="score", optional=True, limits=(0, 20)),
              Field("away_score", "Their goals at the start", default=0, group="score", optional=True, limits=(0, 20)),
              Field("half", "Half", default=0, group="time", optional=True, options=("1st half", "2nd half")),
              Field("minutes", "Minutes shown", default=45, group="time", optional=True, limits=(1, 45)),
              Field("restart", "Starts with", default=0, group="restart", optional=True, options=RESTARTS),
              Field("restart_by", "Taken by", default=0, group="restart", optional=True, options=("You", "Opponent")),
              Field("energy", "Energy cost", default=2),
              Field("coins", "Coins", default=5000, group="pay"),
              Field("xp", "XP", default=10, group="pay"))

    def check(self, node):
        return [] if "season" in node else ["all the game's match slots are in use: remove another match"]

    def season_spec(self, node):
        value = lambda key: self.value(node, key)
        start = MatchStart(SCENARIOS + node["id"], node["opponent"],
                           *(value(k) for k in ("rating", "home_score", "away_score", "half", "minutes")))
        return SeasonSpec(node["season"], node["scenario"], node["energy"], node["coins"], node["xp"], start)

    def start(self, placed, request):
        users.spend(placed.node["energy"])
        return matches.begin(MatchPlay(placed, request))
