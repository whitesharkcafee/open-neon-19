"""The campaigns a manager can see: the events of events.py. The tile in the middle of the
main menu opens the featured one (tools/gather_content.py: hub_config).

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
    1 stanzaList: UserStanzaList {1 campaignId, 2 campaignName, 3 chapterId, 4 chapterName,
      5 stanzasList}, 2 chapterList: UserChapterList (as above)
    Stanza {1 id, 2 name, 3 version, 5 stanzaType, 8 schedule: Schedule {1 showTime,
    2 startTime, 3 endTime, 4 eventDuration, 6 hideTime}, 9 isVisible, 10 isUnlocked,
    11 isComplete, 15 title, 19 icon, 21 xCord, 22 yCord, 23 nextStanzasList:
    NextStanza {1 stanzaId}, 32 tileEnabled}

A map's picture is columns x rows tiles of 256 pixels (content/art.json holds them); the
client asks for the chapter's `map` followed by the tile's number, row by row.
"""
import json

import events
import rpc
import users

COMPONENT = 0x83            # a stanza that places a layout on the map, not a button


def listing() -> bytes:
    out = b""
    for order, event in enumerate(events.listed(), 1):
        campaign = rpc.integer(1, event["id"]) + rpc.blob(2, event["name"]) + rpc.blob(3, event.get("tag", events.TAG))
        for number, value in ((6, 1), (7, 1), (8, 0), (11, order)):
            campaign += rpc.integer(number, value)
        title = events.text_key("event", event, "title")
        campaign += (rpc.blob(12, title) + rpc.blob(13, events.text_key("event", event, "description") or title)
                     + rpc.blob(14, event["tile"]))
        out += rpc.group(1, campaign)
    return out


def chapter_record(chapter: dict, order: int, won: set) -> bytes:
    ids = [node["id"] for node in chapter["nodes"]]
    title = events.text_key("chapter", chapter, "title")
    colour = int(chapter["colour"], 16)         # lineColor draws the chapter button's outline
    out = rpc.integer(1, chapter["id"]) + rpc.integer(3, ids[0])
    for number, value in ((5, 1), (6, 1), (7, 1), (8, 0), (11, order)):
        out += rpc.integer(number, value)
    out += (rpc.blob(12, title) + rpc.blob(13, events.text_key("chapter", chapter, "description") or title)
            + rpc.blob(15, chapter["map"]) + rpc.blob(16, str(chapter["columns"])) + rpc.blob(17, str(chapter["rows"])))
    highlight = next((n for n in ids if n not in won), ids[-1])
    for number, value in ((20, highlight), (21, colour), (22, colour), (23, colour), (24, len(won & set(ids))),
                          (25, len(ids)), (27, 1)):
        out += rpc.integer(number, value)
    return out


def chapters(name: str) -> bytes:
    """An event's chapters; nothing for a name that is not an event."""
    event = events.get(name)
    if not event:
        return b""
    won = users.won()
    return (rpc.integer(1, event["id"]) + rpc.blob(2, name)
            + b"".join(rpc.group(3, chapter_record(chapter, order, won))
                       for order, chapter in enumerate(event["chapters"], 1)))


def schedule() -> bytes:
    """No time limits (-1). The client crashes on a node without a schedule and
    hides one that ended at 0."""
    return b"".join(rpc.integer(n, -1) for n in (1, 2, 3, 4, 6))


def stanza(placed: events.Placed, won: set) -> bytes:
    node, kind = placed.node, placed.kind
    out = rpc.integer(1, node["id"]) + rpc.blob(2, f"{placed.event['name']}_{node['id']}")
    out += rpc.integer(3, 1) + rpc.integer(5, kind.stanza_type) + kind.stanza_head(node)
    out += rpc.group(8, schedule())
    unlocked, done = placed.unlocked(won), node["id"] in won
    for field, value in ((9, 1), (10, int(unlocked)), (11, int(done))):
        out += rpc.integer(field, value)
    out += kind.stanza_state(node, unlocked, done)
    # A text of the node's own is published under a key (tools/gather_content.py).
    out += rpc.blob(15, events.text_key("node", node, "title")
                    or events.text_key("chapter", placed.chapter, "title"))
    out += rpc.blob(19, f"campaignicon_ICN_{node['icon']}")
    if key := events.text_key("node", node, "description"):
        out += rpc.blob(16, key)
    out += rpc.integer(21, node["x"]) + rpc.integer(22, node["y"])
    if after := placed.following():
        out += rpc.group(23, rpc.integer(1, after["id"]))
    return out + rpc.integer(32, 1)


def component(placed: events.Placed, item) -> bytes:
    """A stanza showing a layout: 20 banner names an element class, 16 description
    sets its properties as name|value pairs. BindingComponent loads a layout and
    gives it the variables in data."""
    out = rpc.integer(1, item.stanza) + rpc.blob(2, f"{placed.event['name']}_{item.name}")
    out += rpc.integer(3, 1) + rpc.integer(5, COMPONENT) + rpc.group(8, schedule())
    for field, value in ((9, 1), (10, 1), (11, 0)):
        out += rpc.integer(field, value)
    out += rpc.blob(16, f"data|{json.dumps(item.data)}|bindingResource|{item.resource}")
    out += rpc.blob(20, "madden.ui.element.binding.BindingComponent")
    return out + rpc.integer(21, item.x) + rpc.integer(22, item.y) + rpc.integer(32, 1)


def stanzas(campaign: int, chapter: int) -> bytes:
    """A chapter's map, with the event's chapters. Nothing for ids that name none."""
    found = events.locate(campaign, chapter)
    if not found:
        return b""
    event, chosen = found
    placed, won = events.placements(chosen), users.won()
    # 3 is the chapter's id: without it the client cannot fetch the map again while it
    # shows it (CampaignService.updateChaptersAndStanzas, after a claim).
    listing = (rpc.integer(1, event["id"]) + rpc.blob(2, event["name"]) + rpc.integer(3, chosen["id"])
               + rpc.blob(4, events.text_key("chapter", chosen, "title")))
    listing += b"".join(rpc.group(5, stanza(p, won)) for p in placed)
    listing += b"".join(rpc.group(5, component(p, item)) for p in placed for item in p.kind.components(p.node))
    return rpc.group(1, listing) + rpc.group(2, chapters(event["name"]))
