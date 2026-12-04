"""What the client is told: game/notification/unread/<id>, which it asks for along
with nearly every request.

Reply: com.ea.fifa.generated.notification.NotificationList {1 notificationsList:
Notification {1 id, 2 type, 3 typeRefId, 6 sent, 7 expires, 20 reward:
Reward {1 itemList: RewardItem {1 reason, 14 genericCurrencyList:
GenericCurrencyValue {1 currencyRef, 2 value}}}}}.

After a match the client shows what it has been told about that match
(SeasonService.consumeNotification): notifications whose type is one of the match
results and whose typeRefId is the match.

The client reads its balances when it starts and takes a price off itself when it
buys, but does not ask again after being paid. USER_UPDATED, whose Notification
29 user is the User of user/load, makes it take them over, silently
(UserService.consumeNotification).
"""
import time

import currencies
import levels
import packs
import rpc
import users

# NotificationType: the season category (0x2000) and its entry; 2 to 5 are the
# match results, in the order of xml_NOTIFICATION_CONFIG (won, lost, tied, forfeit).
SEASON_MATCH_WON = 0x2002
# The campaign category (0x20000) and its entry. Given a reward with items, the
# client's default alert flow goes straight to opening it as a pack
# (DefaultAlertNotificationFlow._handleDefaultType).
CAMPAIGN_REWARD = 0x20001
USER_UPDATED = 0x104            # the system category (0x100)
# Its typeRefId is the level reached, which the alert names; given a reward with
# items, the pack opens after the alert.
LEVEL_UP = 0x103
CHALLENGE_REWARD = 101          # RewardItem.reason of a season challenge's reward
pending = []                    # not yet delivered
held = []                       # kept back until the manager is on a campaign map
paid_since = [False]            # balances changed since the client was last told them
sent = [int(time.time())]       # ids grow from one run of the server to the next


def queue(kind: int, about: int, amounts: dict, pack=0, card=0, later=False, cards=()):
    """Queue a notification of {currency name: amount} paid, about a match or node.
    pack is the id of the card pack (packs.py) the amounts and player cards come in."""
    known = currencies.ids()
    paid = b"".join(rpc.group(14, rpc.integer(1, known[name]) + rpc.integer(2, amount))
                    for name, amount in amounts.items() if name in known)
    # The client opens only items naming a card pack or a player card.
    if pack:
        paid = rpc.integer(3, pack) + paid
        packs.fill(pack, amounts, cards)
    if card:
        paid = rpc.integer(4, card) + paid
    reward = rpc.group(1, rpc.integer(1, CHALLENGE_REWARD) + paid)
    paid_since[0] = paid_since[0] or bool(amounts)
    (held if later else pending).append(_notification(kind, about, rpc.group(20, reward)))


def new_id() -> int:
    sent[0] += 1
    return sent[0]


def _notification(kind: int, about: int, carried: bytes) -> bytes:
    now = int(time.time())
    return (rpc.integer(1, new_id()) + rpc.integer(2, kind) + rpc.integer(3, about)
            + rpc.integer(6, now) + rpc.integer(7, now + 86400) + carried)


def paid():
    """Have the client told its balances anew."""
    paid_since[0] = True


def level_up(later=False):
    """Give the manager the levels their XP has reached, with what they pay, and
    say so: one alert for the level they are now at, and one pack."""
    if not (gained := users.advance()):
        return
    before, now = gained
    amounts, cards = levels.rewards(before + 1, now)
    for card in cards:
        users.grant(card)
    users.receive(amounts)
    if amounts or cards:
        queue(LEVEL_UP, now, amounts, pack=packs.LEVEL.id, later=later, cards=cards)
    else:
        (held if later else pending).append(_notification(LEVEL_UP, now, b""))
    paid_since[0] = True        # the level and the energy cap changed, whatever was paid


def release():
    """Deliver what was held: the client opens a pack as soon as it hears of it,
    and during a match that is behind the match's own screens."""
    pending.extend(held)
    held.clear()


def unread() -> bytes:
    """The waiting notifications, each delivered once."""
    delivered, pending[:] = pending[:], []
    if paid_since[0]:           # first, so the balances are right behind what opens next
        paid_since[0] = False
        delivered.insert(0, _notification(USER_UPDATED, 0, rpc.group(29, users.load())))
    return b"".join(rpc.group(1, n) for n in delivered)
