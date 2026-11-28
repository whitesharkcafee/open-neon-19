"""What the client is told: game/notification/unread/<id>, which it asks for along
with nearly every request.

Reply: com.ea.fifa.generated.notification.NotificationList {1 notificationsList:
Notification {1 id, 2 type, 3 typeRefId, 6 sent, 7 expires, 20 reward:
Reward {1 itemList: RewardItem {1 reason, 14 genericCurrencyList:
GenericCurrencyValue {1 currencyRef, 2 value}}}}}.

After a match the client shows what it has been told about that match
(SeasonService.consumeNotification): notifications whose type is one of the match
results and whose typeRefId is the match.
"""
import time

import currencies
import rpc

# NotificationType: the season category (0x2000) and its entry; 2 to 5 are the
# match results, in the order of xml_NOTIFICATION_CONFIG (won, lost, tied, forfeit).
SEASON_MATCH_WON = 0x2002
CHALLENGE_REWARD = 101          # RewardItem.reason of a season challenge's reward
pending = []                    # not yet delivered
sent = [int(time.time())]       # ids grow from one run of the server to the next


def match_won(match: int, amounts: dict):
    """Queue the news that a match was won, paying {currency name: amount}."""
    known = currencies.ids()
    paid = b"".join(rpc.group(14, rpc.integer(1, known[name]) + rpc.integer(2, amount))
                    for name, amount in amounts.items() if name in known)
    reward = rpc.group(1, rpc.integer(1, CHALLENGE_REWARD) + paid)
    sent[0] += 1
    now = int(time.time())
    pending.append(rpc.integer(1, sent[0]) + rpc.integer(2, SEASON_MATCH_WON) + rpc.integer(3, match)
                   + rpc.integer(6, now) + rpc.integer(7, now + 86400) + rpc.group(20, reward))


def unread() -> bytes:
    """The waiting notifications, each delivered once."""
    delivered, pending[:] = pending[:], []
    return b"".join(rpc.group(1, n) for n in delivered)
