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
import events
import matches
import notifications
import packs
import rpc
import seasons
import squad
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


@override(r"card/open/(\d+)")
def open_card(call):
    return squad.opened(int(call.match[1]))


@override(r"card/pack/open2/(\d+)")
def open_pack(call):
    return packs.opened(int(call.match[1])) if packs.by_id(int(call.match[1])) else None


# --- the maps ---------------------------------------------------------------------

@fallback(r"campaign/get", content=True)
def campaign_list(call):
    return campaigns.listing()


@override(r"campaign/(\w+)/chapter/get")
def chapters(call):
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
    return notifications.unread()


@override(r"season")
def season_list(call):
    return seasons.listing()
