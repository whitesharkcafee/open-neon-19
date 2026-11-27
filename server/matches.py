"""Starting a match of a season: game/season/<season>/week/<week>/challenge/<id>/
gameplan/<id>/lineup/<id>/campaign/<id>/chapter/<id>/stanza/<id>.

The reply is com.playfish.kiwi.model.match.Match: 1 matchId, 2 matchType,
3 matchState: MatchState {2 matchAccepted, 3 settings: MatchSettings {1 halfLength,
4 isFirstExperience, 19 modeType}, 4 homeUid, 5 awayUid, 6 homeTeamId, 7 awayTeamId,
10 half, 12 gameClock, 48/49 home/awayTeamSideInfo: SideInfo {1 gameplanId,
2 formationId}, 54 homeCampaignStanzaLink {1 campaign, 2 chapter, 3 stanza}},
4 turnList: MatchTurn {1 turnId, 6 homeLineup, 7 awayLineup, 14 half} (the client
takes the last turn's lineups), 5 matchOwnerUid, 9 dummyAiMatch.
"""
import os
import re

import rpc
import squad
import users

START = re.compile(r"season/(\d+)/week/(\d+)/challenge/(\d+)/gameplan/(\d+)/lineup/(\d+)"
                   r"/campaign/(\d+)/chapter/(\d+)/stanza/(\d+)")
OPPONENT = 242      # the team "Learn to Shoot" names (proto_SEASONS: opponentTeam)
# A skill game: the client shows its drill controls for match type 3 whose
# settings have mode 1, 2 or 4 (HUDNode._needsSkillGameNodes).
SKILL_GAME, MODE = 3, int(os.environ.get("FM19_MODE", "2"))
# The drill, one of the released data's skillgames_* files.
DRILL = os.environ.get("FM19_DRILL", "tutorial_shooting")


def start(route: re.Match) -> bytes:
    campaign, chapter, stanza = (int(route[n]) for n in (6, 7, 8))
    link = rpc.integer(1, campaign) + rpc.integer(2, chapter) + rpc.integer(3, stanza)
    state = rpc.integer(2, 1) + rpc.group(3, rpc.integer(1, 45) + rpc.integer(4, 1) + rpc.integer(19, MODE))
    for number, value in ((4, users.ACCOUNT), (5, 0), (6, 0), (7, OPPONENT), (10, 0), (12, 0)):
        state += rpc.integer(number, value)
    side = rpc.integer(1, int(route[4])) + rpc.integer(2, squad.FORMATION) + rpc.integer(3, 0)
    # ScenarioSettings {1 scenarioType, 2 timeRemainingInHalf, 3 restartHalf,
    # 4 homeRestarts, 5 restartType, 6 overtimeFormat}
    scenario = rpc.blob(1, DRILL) + b"".join(rpc.integer(n, v) for n, v in ((2, 0), (3, 0), (4, 1), (5, 0), (6, 0)))
    state += rpc.group(50, scenario)
    state += rpc.group(48, side) + rpc.group(49, side) + rpc.group(54, link)
    ours = squad.lineup(squad.squad())      # the opponent borrows it for now
    turn = rpc.integer(1, 1) + rpc.group(6, ours) + rpc.group(7, ours) + rpc.integer(14, 0)
    return (rpc.integer(1, 1) + rpc.integer(2, SKILL_GAME) + rpc.group(3, state) + rpc.group(4, turn)
            + rpc.integer(5, users.ACCOUNT) + rpc.integer(9, 1))
