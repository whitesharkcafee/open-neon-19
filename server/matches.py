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

import notifications
import rpc
import squad
import users

START = re.compile(r"season/(\d+)/week/(\d+)/challenge/(\d+)/gameplan/(\d+)/lineup/(\d+)"
                   r"/campaign/(\d+)/chapter/(\d+)/stanza/(\d+)")
OPPONENT = 242      # the team "Learn to Shoot" names (proto_SEASONS: opponentTeam)
# The manager's side wears this team's kits (the released data has none for team 0).
HOME = 1
# A skill game: the client shows its drill controls for match type 3 whose
# settings have mode 1, 2 or 4 (HUDNode._needsSkillGameNodes).
SKILL_GAME, MODE = 3, int(os.environ.get("FM19_MODE", "2"))
# The drill, one of the released data's skillgames_* files. The engine takes it
# from MatchState 43, DrillState {2 attemptsComplete, 3 attemptsSuccessful,
# 8 drillType, 9 drillResourceName, 10 lineupSlotsList}, and loads
# tgfiles/skillgames/<name> for this match type.
DRILL = os.environ.get("FM19_DRILL", "tutorial_shooting")
DRILL_FILE = DRILL + ".tg"


# The client reports a running match: game/season/challenge/update/<season>/<week>/
# <challenge> with MatchUpdateInfo {1 matchId, 2 scrimState, 4 drillState, 7 matchType},
# and takes the reply as the match from then on (an empty one has no settings, and
# the client crashes reading them).
UPDATE = re.compile(r"season/challenge/update/(\d+)/(\d+)/(\d+)")
# What Learn to Shoot costs and pays (the season entry gather_content.py publishes).
ENERGY, WIN_COINS, WIN_XP = 1, 3000, 3
HOME_WIN = 1        # MatchState.result (assumed)
MATCH = 1           # the matchId of every match so far
SUCCESS = 2         # DrillState.result of a drill that was won
current = {}        # the last match started: its reply and drill's lineup slots


def update(payload: bytes) -> bytes:
    """The match started last, with the drill's progress as the client reports it."""
    if not current:
        return None
    progress = dict((f, v) for f, v in rpc.decode(payload)[0] if f == 4).get(4)
    if progress is None:
        return current["reply"]()
    counts = dict(progress)
    if counts.get(4) == SUCCESS and not current["paid"]:
        current["paid"] = True          # the client may report the win again
        users.complete(current["stanza"])
        users.reward(WIN_COINS, WIN_XP)
        notifications.match_won(MATCH, {"COIN": WIN_COINS, "XP": WIN_XP})
    return current["reply"](tuple(counts.get(n, 0) for n in (2, 3, 4)))


def just_won(season: int) -> bool:
    """Whether the match started last is of this season and has been won."""
    return current.get("paid", False) and current.get("season") == season


def start(route: re.Match) -> bytes:
    campaign, chapter, stanza = (int(route[n]) for n in (6, 7, 8))
    link = rpc.integer(1, campaign) + rpc.integer(2, chapter) + rpc.integer(3, stanza)
    state = rpc.integer(2, 1) + rpc.group(3, rpc.integer(1, 45) + rpc.integer(4, 1) + rpc.integer(19, MODE))
    for number, value in ((4, users.ACCOUNT), (5, 0), (6, HOME), (7, OPPONENT), (10, 0), (12, 0)):
        state += rpc.integer(number, value)
    side = rpc.integer(1, int(route[4])) + rpc.integer(2, squad.FORMATION) + rpc.integer(3, 0)
    # ScenarioSettings {1 scenarioType, 2 timeRemainingInHalf, 3 restartHalf,
    # 4 homeRestarts, 5 restartType, 6 overtimeFormat}
    scenario = rpc.blob(1, DRILL) + b"".join(rpc.integer(n, v) for n, v in ((2, 0), (3, 0), (4, 1), (5, 0), (6, 0)))
    state += rpc.group(50, scenario)
    cards = squad.squad()
    slots = sorted(position for _, position, _, _ in cards if position <= 27)
    head, state = state, b""
    state += rpc.group(48, side) + rpc.group(49, side) + rpc.group(54, link)
    ours = squad.lineup(cards)      # the opponent borrows it for now
    turn = rpc.integer(1, 1) + rpc.group(6, ours) + rpc.group(7, ours) + rpc.integer(14, 0)
    def reply(progress=(0, 0, 0)) -> bytes:
        done, successful, result = progress
        drill = rpc.integer(2, done) + rpc.integer(3, successful) + rpc.integer(8, 0) + rpc.blob(9, DRILL_FILE)
        if result:
            drill += rpc.integer(4, result)
        drill += b"".join(rpc.integer(10, slot) for slot in slots)
        # A won drill ends the match: MatchState 19 homeScore and 42 result.
        outcome = rpc.integer(19, 1) + rpc.integer(42, HOME_WIN) if result == SUCCESS else b""
        return (rpc.integer(1, MATCH) + rpc.integer(2, SKILL_GAME)
                + rpc.group(3, head + rpc.group(43, drill) + outcome + state)
                + rpc.group(4, turn) + rpc.integer(5, users.ACCOUNT) + rpc.integer(9, 1))

    users.spend(ENERGY)
    current["reply"], current["stanza"], current["paid"] = reply, stanza, False
    current["season"] = int(route[1])
    return reply()
