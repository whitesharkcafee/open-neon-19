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
import packs
import rpc

# NotificationType: the season category (0x2000) and its entry; 2 to 5 are the
# match results, in the order of xml_NOTIFICATION_CONFIG (won, lost, tied, forfeit).
SEASON_MATCH_WON = 0x2002
# The campaign category (0x20000) and its entry. Given a reward with items, the
# client's default alert flow goes straight to opening it as a pack
# (DefaultAlertNotificationFlow._handleDefaultType).
CAMPAIGN_REWARD = 0x20001
CHALLENGE_REWARD = 101          # RewardItem.reason of a season challenge's reward
pending = []                    # not yet delivered
held = []                       # kept back until the manager is on a campaign map
sent = [int(time.time())]       # ids grow from one run of the server to the next


def queue(kind: int, about: int, amounts: dict, pack=0, card=0, later=False):
    """Queue a notification of {currency name: amount} paid, about a match or node.
    pack is the id of the card pack (packs.py) the amounts come in."""
    known = currencies.ids()
    paid = b"".join(rpc.group(14, rpc.integer(1, known[name]) + rpc.integer(2, amount))
                    for name, amount in amounts.items() if name in known)
    # The client opens only items naming a card pack or a player card.
    if pack:
        paid = rpc.integer(3, pack) + paid
        packs.fill(pack, amounts)
    if card:
        paid = rpc.integer(4, card) + paid
    reward = rpc.group(1, rpc.integer(1, CHALLENGE_REWARD) + paid)
    sent[0] += 1
    now = int(time.time())
    notification = (rpc.integer(1, sent[0]) + rpc.integer(2, kind) + rpc.integer(3, about)
                    + rpc.integer(6, now) + rpc.integer(7, now + 86400) + rpc.group(20, reward))
    (held if later else pending).append(notification)


def release():
    """Deliver what was held: the client opens a pack as soon as it hears of it,
    and during a match that is behind the match's own screens."""
    pending.extend(held)
    held.clear()


def unread() -> bytes:
    """The waiting notifications, each delivered once."""
    delivered, pending[:] = pending[:], []
    return b"".join(rpc.group(1, n) for n in delivered)
