"""The manager's seasons: game/season. So far one live event, Learn to Shoot.

Reply: com.ea.fifa.model.season.Seasons {1 header: SeasonsHeader {1 version},
3 liveEventList: Season {1 id, 4 weekList: SeasonWeek {1 id, 3 index,
5 challengeList: Challenge {1 id, 3 status, 9 hasPassed}}, 6 version}}.

Without the season here the client has no current challenge, and shows a drill as
an ordinary match.
"""
import campaigns
import rpc
import users

OPEN = 1        # Challenge.status


def listing() -> bytes:
    seasons = b""
    for node, season in campaigns.GAMES.items():
        challenge = rpc.integer(1, 1) + rpc.integer(3, OPEN) + rpc.integer(9, int(node in users.won()))
        week = rpc.integer(1, 1) + rpc.integer(3, 0) + rpc.group(5, challenge)
        seasons += rpc.group(3, rpc.integer(1, season) + rpc.group(4, week) + rpc.integer(6, 1))
    return rpc.group(1, rpc.integer(1, 1)) + seasons
