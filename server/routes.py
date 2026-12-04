"""What each call of game/batch is answered with, route by route.

A route is the call's path without "game/". Two tables list them, each entry a pattern
(matched against the whole route) and a function of the Call:

    override   always answers, ahead of any response file; most need the original content
    fallback   answers when no response file (server/responses/) does

A function returns the reply's bytes, or None if it has no reply to that call. The tables are filled by the decorators below and, for what only the HTTP server
can do (settings, sessions), by server.py.
"""
import re
import time
from typing import NamedTuple

import campaigns
import club
import events
import market
import matches
import news
import notifications
import packs
import rpc
import seasons
import squad
import store
import training
import users


class Call(NamedTuple):
    game: int           # the client's major version
    batch_id: int
    route: str
    match: re.Match     # of the pattern that was matched
    payload: bytes


OVERRIDES, FALLBACKS = [], []


def override(pattern: str, content: bool = True):
    """Register an answer; with content, only when the original content is mirrored."""
    def add(function):
        OVERRIDES.append((re.compile(pattern), function, content))
        return function
    return add


def fallback(pattern: str, content: bool = False):
    def add(function):
        FALLBACKS.append((re.compile(pattern), function, content))
        return function
    return add


def answer(game: int, batch_id: int, route: str, payload: bytes, canned):
    """The reply to a call: `canned` (a response file's bytes, or None) unless a route
    of the tables says otherwise."""
    for pattern, function, content in OVERRIDES:
        if found := pattern.fullmatch(route):
            if content and not squad.available():
                return canned
            return function(Call(game, batch_id, route, found, payload))
    if canned is None:
        for pattern, function, content in FALLBACKS:
            if found := pattern.fullmatch(route):
                if content and not squad.available():
                    return b""
                return function(Call(game, batch_id, route, found, payload))
    return canned


# --- the account ------------------------------------------------------------------

@override(r"user/name/set", content=False)
def set_name(call):
    return users.set_name(call.payload)


@fallback(r"user/load")
def user_load(call):
    return users.load()


@fallback(r"tutorial/get")
def tutorial(call):
    return users.tutorial()


@fallback(r"unlockkey/getallkeys")
def unlock_keys(call):
    return users.unlock_keys()


@fallback(r"system/getServerTime")
def server_time(call):
    """com.playfish.kiwi.model.data.Variant: the time in milliseconds, as longValue
    (7, zigzag) and ulongValue (8)."""
    now = int(time.time() * 1000)
    return rpc.integer(7, now << 1) + rpc.integer(8, now)


@fallback(r"telemetry/logNonSessionEvent")
def telemetry(call):
    return b""      # nothing to answer


# --- the club's looks and the preferences -------------------------------------------

@fallback(r"user/inventory")
def inventory(call):
    return club.inventory()


@override(r"user/(team)/set\?teamId=(\d+)", content=False)
@override(r"user/(logo|uniform)/set/(\d+)", content=False)
def choose(call):
    return club.choose(call.match[1], int(call.match[2]))


@fallback(r"user/settings")
def preferences(call):
    return club.preferences()


@override(r"user/settings/set", content=False)
def set_preferences(call):
    return club.set_preferences(call.payload)


# --- the squad --------------------------------------------------------------------

@fallback(r"user/roster", content=True)
def roster(call):
    return squad.roster_lineup()


@override(r"team/swapLineupSlots/(\d+)/(\d+)/\d+")
def swap(call):
    return squad.swap(int(call.match[1]), int(call.match[2]))


@override(r"team/replaceCardOnLineup/\d+/(\d+)/(\d+)")
def replace(call):
    return squad.replace(int(call.match[1]), int(call.match[2]))


@override(r"team/lineup/\d+/applyBestLineup")
def apply_best(call):
    return squad.apply_best()


@override(r"team/refreshBestLineups/\d+")
def refresh_best(call):
    return squad.refreshed()


@override(r"card/open/(\d+)")
def open_card(call):
    return squad.opened(int(call.match[1]))


@override(r"card/pack/open2/(\d+)")
def open_pack(call):
    return packs.opened(int(call.match[1])) if packs.known(int(call.match[1])) else None


@override(r"player_leveling/train/(\d+)(?:/.*)?")
def train_card(call):
    return training.train(int(call.match[1]), call.payload)


# --- the store --------------------------------------------------------------------

@override(r"store/get_config_by_type/\w+")
def store_listing(call):
    return store.listing()


@override(r"store/get_config_custom_items")
def store_custom_items(call):
    return store.custom_items()


@override(r"store/buy(_with_wildcard)?/(\d+)(/.*)?")
def store_buy(call):
    return store.buy(int(call.match[2]), 1 if call.match[1] else 0)


# --- the maps ---------------------------------------------------------------------

@fallback(r"campaign/get", content=True)
def campaign_list(call):
    return campaigns.listing()


@override(r"campaign/(\w+)/chapter/get")
def chapters(call):
    notifications.level_up(later=True)  # XP from before levels were given
    notifications.release()
    return campaigns.chapters(call.match[1])


@override(r"campaign/(\d+)/chapter/(\d+)/getMega")
def chapter_map(call):
    return campaigns.stanzas(int(call.match[1]), int(call.match[2]))


@override(r"campaign/\w+/chapter/\w+/stanza/(\w+)_(\d+)/claimReward")
def claim(call):
    """The stanza is named by its event's name and its id."""
    placed = events.find(int(call.match[2]))
    if placed and placed.event["name"] == call.match[1]:
        placed.kind.claim(placed)
    return b""


# --- matches and what they lead to ------------------------------------------------

@override(matches.START.pattern)
def start_match(call):
    request = matches.Request.parse(call.match)
    placed = events.find(request.stanza)
    return placed.kind.start(placed, request) if placed else None


@override(matches.UPDATE.pattern)
def update_match(call):
    return matches.update(call.payload)


@override(r"notification/unread/\d+")
def notifications_unread(call):
    market.deliver()
    news.deliver()
    return notifications.unread()


@fallback(r"notification/mark/read/(\d+)", content=True)
def notification_read(call):
    market.collect(int(call.match[1]))
    return b""


# --- the transfer market ----------------------------------------------------------

@fallback(r"user/login")
def login(call):
    market.relaunched()
    news.relaunched()
    return b""


@override(r"auction/search")
def auction_search(call):
    return market.search(call.payload)


@override(r"auction/get/mybids")
def auction_bids(call):
    return market.my_bids(call.payload)


@override(r"auction/get/mylistings")
def auction_listings(call):
    return market.my_listings(call.payload)


@override(r"auction/get/my(?:bid|listing)details")
def auction_details(call):
    return market.details(call.payload)


@override(r"auction/get/suggestedPrice")
def auction_price(call):
    return market.suggested(call.payload)


@override(r"auction/bid")
def auction_bid(call):
    return market.bid(call.payload)


@override(r"auction/buy")
def auction_buy(call):
    return market.buy(call.payload)


@override(r"auction/sell")
def auction_sell(call):
    return market.sell(call.payload)


@override(r"season")
def season_list(call):
    return seasons.listing()
