"""The manager's seasons: game/season. One live event for each node of the maps that plays
a season of the released data (a drill): its objective, and whether it is won.

Reply: com.ea.fifa.model.season.Seasons {1 header: SeasonsHeader {1 version},
3 liveEventList: Season {1 id, 4 weekList: SeasonWeek {1 id, 3 index,
5 challengeList: Challenge {1 id, 3 status, 4 stateList, 5 successList, 6 failureList
(ConditionState {1 id, 2 value, 3 complete}), 8 type, 9 hasPassed}}, 6 version}}.

Without the season here the client has no current challenge, and shows a drill as
an ordinary match.
"""
import events
import matches
import rpc
import users

OPEN, PASSED = 1, 4         # Challenge.status


def listing() -> bytes:
    seasons, won_nodes = b"", users.won()
    for placed in events.placements():
        season = placed.kind.season(placed.node)
        if season is None:
            continue
        won = int(placed.id in won_nodes)
        # PASSED only for the match just won: the results screen offers "Try Again"
        # for any other status, and the client reads this right after the win.
        status = PASSED if matches.just_won(season) else OPEN
        challenge = rpc.integer(1, 1) + rpc.integer(3, status) + rpc.integer(9, won)
        if placed.kind.challenge_type:
            challenge += rpc.integer(8, placed.kind.challenge_type)
        # The scenario's conditions (proto_SEASONS: two states, one each to
        # succeed and fail), which the results screen reads its progress from.
        for field, condition, met in ((4, 1, won), (4, 2, 0), (5, 1, won), (6, 1, 0)):
            challenge += rpc.group(field, rpc.integer(1, condition) + rpc.integer(2, met) + rpc.integer(3, met))
        week = rpc.integer(1, 1) + rpc.integer(3, 0) + rpc.group(5, challenge)
        seasons += rpc.group(3, rpc.integer(1, season) + rpc.group(4, week) + rpc.integer(6, 1))
    return rpc.group(1, rpc.integer(1, 1)) + seasons
