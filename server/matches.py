"""Starting and following a match from a map node.

Starting: game/season/<season>/week/<week>/challenge/<id>/gameplan/<id>/lineup/<id>/
campaign/<id>/chapter/<id>/stanza/<id>. The node's kind (nodes/) answers it, with the
help of Play, which holds what every match has.

The reply is com.playfish.kiwi.model.match.Match: 1 matchId, 2 matchType,
3 matchState: MatchState {2 matchAccepted, 3 settings: MatchSettings {1 halfLength,
4 isFirstExperience, 19 modeType}, 4 homeUid, 5 awayUid, 6 homeTeamId, 7 awayTeamId,
10 half, 12 gameClock, 19 homeScore, 42 result, 43 drillState, 48/49 home/awayTeamSideInfo:
SideInfo {1 gameplanId, 2 formationId}, 50 scenarioSettings, 54 homeCampaignStanzaLink
{1 campaign, 2 chapter, 3 stanza}}, 4 turnList: MatchTurn {1 turnId, 6 homeLineup,
7 awayLineup, 14 half} (the client takes the last turn's lineups), 5 matchOwnerUid,
9 dummyAiMatch.

The client reports a running match: game/season/challenge/update/<season>/<week>/
<challenge> with MatchUpdateInfo {1 matchId, 2 scrimState, 4 drillState, 7 matchType},
and takes the reply as the match from then on (an empty one has no settings, and
the client crashes reading them).
"""
import os
import re
from typing import NamedTuple

import rpc
import squad
import users

START = re.compile(r"season/(\d+)/week/(\d+)/challenge/(\d+)/gameplan/(\d+)/lineup/(\d+)"
                   r"/campaign/(\d+)/chapter/(\d+)/stanza/(\d+)")
UPDATE = re.compile(r"season/challenge/update/(\d+)/(\d+)/(\d+)")
# A skill game: the client shows its drill controls for match type 3 whose
# settings have mode 1, 2 or 4 (HUDNode._needsSkillGameNodes).
SKILL_GAME, MODE = 3, int(os.environ.get("FM19_MODE", "2"))
HOME_WIN = 1        # MatchState.result (assumed)
MATCH = 1           # the matchId of every match so far


class Request(NamedTuple):
    """What the client says when it starts a match."""
    season: int
    week: int
    challenge: int
    gameplan: int
    lineup: int
    campaign: int
    chapter: int
    stanza: int

    @classmethod
    def parse(cls, found: re.Match):
        return cls(*(int(n) for n in found.groups()))


class Play:
    """A match started from a node, which the client then reports on. Subclasses
    say what the match is (reply) and what its progress means (update)."""

    def __init__(self, placed, request: Request):
        self.placed, self.season, self.paid = placed, request.season, False
        self.cards = squad.squad()
        side = rpc.integer(1, request.gameplan) + rpc.integer(2, squad.FORMATION) + rpc.integer(3, 0)
        # The client reads the link back by the chapter it asked for: any other number
        # here points it at a chapter that is not there and the engine crashes. So the
        # link repeats the request.
        link = (rpc.integer(1, request.campaign) + rpc.integer(2, request.chapter)
                + rpc.integer(3, request.stanza))
        self.sides = rpc.group(48, side) + rpc.group(49, side) + rpc.group(54, link)
        ours = squad.lineup(self.cards)
        theirs = self.opponents()
        self.turn = (rpc.integer(1, 1) + rpc.group(6, ours)
                     + rpc.group(7, squad.lineup(theirs) if theirs else ours) + rpc.integer(14, 0))

    def message(self, opponent: int, match_type: int, scenario=b"", extra=b"", outcome=b"",
                mode=MODE, half_length=45, half=0, clock=0) -> bytes:
        """The Match: the scenario (MatchState 50) and `extra` (a kind's own state, such
        as the drill's) come between the usual fields and the sides; `outcome` after."""
        state = rpc.integer(2, 1) + rpc.group(3, rpc.integer(1, half_length) + rpc.integer(4, 1) + rpc.integer(19, mode))
        for number, value in ((4, users.ACCOUNT), (5, 0), (6, users.team()), (7, opponent), (10, half), (12, clock)):
            state += rpc.integer(number, value)
        state += rpc.group(50, scenario) if scenario else b""
        return (rpc.integer(1, MATCH) + rpc.integer(2, match_type)
                + rpc.group(3, state + extra + outcome + self.sides)
                + rpc.group(4, self.turn) + rpc.integer(5, users.ACCOUNT) + rpc.integer(9, 1))

    def opponents(self) -> list:
        """The other side's cards, as squad.squad() lists ours; empty to borrow ours."""
        return []

    def reply(self) -> bytes:
        raise NotImplementedError

    def update(self, report: dict):
        """The reply to a report: MatchUpdateInfo as a dict {field: value}."""
        raise NotImplementedError


current = None      # the Play started last


def begin(play: Play) -> bytes:
    global current
    current = play
    return play.reply()


def update(payload: bytes):
    """The match started last, with its progress as the client reports it."""
    if current is None:
        return None
    return current.update(dict(rpc.decode(payload)[0]))


def just_won(season: int) -> bool:
    """Whether the match started last is of this season and has been won."""
    return current is not None and current.paid and current.season == season
