"""The campaigns a manager can see. So far one: Kick-Off, which the tile in the
middle of the main menu opens (tools/gather_content.py: hub_config).

Reply to game/campaign/get: com.ea.fifa.model.campaign.UserCampaignList
    1 definitionsList: Campaign {1 id, 2 name, 3 tagsList, 6 isVisible,
    7 isUnlocked, 8 isComplete, 11 sortOrder, 12 title, 13 description, 14 image}
Reply to game/campaign/<name>/chapter/get: UserChapterList
    1 campaignId, 2 campaignName, 3 chaptersList: Chapter {1 id, 3 rootStanzaIdsList,
    5 version, 6 isVisible, 7 isUnlocked, 8 isComplete, 11 sortOrder, 12 title,
    13 description, 15 mapImage, 16 mapWidth, 17 mapHeight, 20 highlightStanzaId,
    21 lineColor, 22 glowColor, 23 completedColor, 24 stanzasCompleted,
    25 totalStanzas, 27 progressVisibility}
Reply to game/campaign/<id>/chapter/<id>/getMega: MegaStanzaList
    1 stanzaList: UserStanzaList {1 campaignId, 2 campaignName, 4 chapterName,
      5 stanzasList}, 2 chapterList: UserChapterList (as above)
    Stanza {1 id, 2 name, 3 version, 5 stanzaType, 8 schedule: Schedule {1 showTime,
    2 startTime, 3 endTime, 4 eventDuration, 6 hideTime}, 9 isVisible, 10 isUnlocked,
    11 isComplete, 15 title, 19 icon, 21 xCord, 22 yCord, 23 nextStanzasList:
    NextStanza {1 stanzaId}, 32 tileEnabled}
"""
import json

import rpc
import users

NAME = "kickoff"
TAG = "mobilemaster"        # server/data/settings.json: mobilemaster_campaign_name_tag


def listing() -> bytes:
    campaign = rpc.integer(1, 1) + rpc.blob(2, NAME) + rpc.blob(3, TAG)
    for number, value in ((6, 1), (7, 1), (8, 0), (11, 1)):
        campaign += rpc.integer(number, value)
    campaign += (rpc.blob(12, "openneon_kickoff") + rpc.blob(13, "openneon_kickoff")
                 + rpc.blob(14, "campaigntile_OPENNEON_KICKOFF"))
    return rpc.group(1, campaign)


# The background: 6 x 3 tiles of 256 pixels the APK holds (content/art.json). The
# client asks for MAP followed by the tile's number, row by row.
MAP = "openneon_kickoff_MAP_"
ORANGE = 0xF26A1B           # lineColor draws the chapter button's outline
# The map's nodes, placed after a screenshot of the released game (map units, 768
# high): (icon, x, y). What each one plays is still to be done.
NODES = (("CONE", 102, 259), ("PLAYER", 309, 323), ("CONE", 464, 321), ("CONE", 554, 431),
         ("PLAYER", 733, 428), ("MATCH", 905, 424), ("PLAYER", 1015, 323), ("MATCH", 1190, 323))
STANZAS = len(NODES)        # the released Kick-Off counted "0/8"
# Player cards standing above the player nodes: (card id, x, y). Joelinton,
# N'Dicka and Brandt, as in the released game.
PREVIEWS = ((10223334, 218, 77), (10236403, 642, 182), (10212194, 924, 77))
# What a node plays: stanzaType 2 shows the event panel, for the season that
# typeRefStr/typeRef names in the released season data (proto_SEASONS_CONFIG).
EVENT = 2
GAMES = {1: 9000}           # node 1: "Learn to Shoot" (ftue_shootingTutorial_title)
COMPONENT = 0x83            # a node that places a layout on the map, not a button


def chapters(name: str) -> bytes:
    if name != NAME:
        return b""
    chapter = rpc.integer(1, 1) + rpc.integer(3, 1)
    for number, value in ((5, 1), (6, 1), (7, 1), (8, 0), (11, 1)):
        chapter += rpc.integer(number, value)
    chapter += (rpc.blob(12, "openneon_training") + rpc.blob(13, "openneon_training")
                + rpc.blob(15, MAP) + rpc.blob(16, "6") + rpc.blob(17, "3"))
    won = users.won()
    highlight = min(set(range(1, STANZAS + 1)) - won, default=STANZAS)
    for number, value in ((20, highlight), (21, ORANGE), (22, ORANGE), (23, ORANGE), (24, len(won)),
                          (25, STANZAS), (27, 1)):
        chapter += rpc.integer(number, value)
    return rpc.integer(1, 1) + rpc.blob(2, NAME) + rpc.group(3, chapter)


def schedule() -> bytes:
    """No time limits (-1). The client crashes on a node without a schedule and
    hides one that ended at 0."""
    return b"".join(rpc.integer(n, -1) for n in (1, 2, 3, 4, 6))


def stanza(number: int) -> bytes:
    icon, x, y = NODES[number - 1]
    out = rpc.integer(1, number) + rpc.blob(2, f"{NAME}_{number}")
    out += rpc.integer(3, 1) + rpc.integer(5, EVENT if number in GAMES else 1)
    if number in GAMES:
        out += rpc.integer(6, GAMES[number]) + rpc.blob(7, str(GAMES[number]))
        out += rpc.integer(29, 1)       # the lineups that may play it (squad.py: ours is 1)
    out += rpc.group(8, schedule())
    won = users.won()
    # A node opens when the one before it is won, once there is something to play.
    unlocked = number in GAMES and (number == 1 or number - 1 in won)
    for field, value in ((9, 1), (10, int(unlocked)), (11, int(number in won))):
        out += rpc.integer(field, value)
    title = "CAM_ONB_Stanza_Title_1001" if number == 1 else "openneon_training"
    out += rpc.blob(15, title) + rpc.blob(19, f"campaignicon_ICN_{icon}")
    if number == 1:
        out += rpc.blob(16, "onb_chp1_n1_desc")
    out += rpc.integer(21, x) + rpc.integer(22, y)
    if number < STANZAS:
        out += rpc.group(23, rpc.integer(1, number + 1))
    return out + rpc.integer(32, 1)


def preview(number: int, card: int, x: int, y: int) -> bytes:
    """A map node showing a card: 20 banner names an element class, 16 description
    sets its properties as name|value pairs. BindingComponent loads a layout and
    gives it the variables in data."""
    data = json.dumps({"playerID": card, "itemSize": 1, "scale": 1.4})
    out = rpc.integer(1, number) + rpc.blob(2, f"{NAME}_card_{number}")
    out += rpc.integer(3, 1) + rpc.integer(5, COMPONENT) + rpc.group(8, schedule())
    for field, value in ((9, 1), (10, 1), (11, 0)):
        out += rpc.integer(field, value)
    out += rpc.blob(16, f"data|{data}|bindingResource|component_PLAYERCARDPREVIEW")
    out += rpc.blob(20, "madden.ui.element.binding.BindingComponent")
    return out + rpc.integer(21, x) + rpc.integer(22, y) + rpc.integer(32, 1)


def stanzas(campaign: int, chapter: int) -> bytes:
    if (campaign, chapter) != (1, 1):
        return b""
    listing = rpc.integer(1, 1) + rpc.blob(2, NAME) + rpc.blob(4, "openneon_training")
    listing += b"".join(rpc.group(5, stanza(n)) for n in range(1, STANZAS + 1))
    listing += b"".join(rpc.group(5, preview(STANZAS + n, *card)) for n, card in enumerate(PREVIEWS, 1))
    return rpc.group(1, listing) + rpc.group(2, chapters(NAME))
