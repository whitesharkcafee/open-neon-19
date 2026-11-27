"""The campaigns a manager can see. So far one: the quick match in the middle of
the main menu.

Reply to game/campaign/get: com.ea.fifa.model.campaign.UserCampaignList
    1 definitionsList: Campaign {1 id, 2 name, 3 tagsList, 6 isVisible,
    7 isUnlocked, 8 isComplete, 11 sortOrder, 12 title, 13 description, 14 image}
"""
import rpc

TAG = "mobilemaster"        # server/data/settings.json: mobilemaster_campaign_name_tag


def listing() -> bytes:
    campaign = rpc.integer(1, 1) + rpc.blob(2, TAG) + rpc.blob(3, TAG)
    for number, value in ((6, 1), (7, 1), (8, 0), (11, 1)):
        campaign += rpc.integer(number, value)
    campaign += (rpc.blob(12, "openneon_quickmatch") + rpc.blob(13, "openneon_quickmatch")
                 + rpc.blob(14, "campaigntile_OPENNEON_QUICKMATCH"))
    return rpc.group(1, campaign)
