"""A manager's balances, which the top bar reads.

User.currenciesList (field 59): repeated com.ea.fifa.generated.catalog.GenericCurrencyValue
    1 currencyRef: the currency's id in xml_GENERIC_CURRENCY_CONFIG, 2 value,
    3 dripInfo: GenericCurrencyDripInfo, for energy, which refills over time:
      1 cap, 2 seconds between refills, 3 amount of a refill, 4 time of the last one
"""
import re
import time

import rpc
import squad

# Which balance of users.py each currency shows (None: a new manager has none).
# CASH is the FIFA Points of the released game, CASHGEM its gems.
BALANCES = {"COIN": "coins", "CASH": "cash", "CASHGEM": None, "STAMINA": "stamina"}


def ids() -> dict:
    """{currency name: id} from the original configuration, if mirrored."""
    if not (squad.MIRROR / "fm19.sqlite").is_file():
        return {}
    text = squad.mirrored("xml_GENERIC_CURRENCY_CONFIG").read_text(errors="replace")
    found = {}
    for entry in re.findall(r"<currencies>(.*?)</currencies>", text, re.S):
        name, number = re.search(r"<name>([^<]*)</name>", entry), re.search(r"<id>(-?\d+)</id>", entry)
        if name and number:
            found[name[1]] = int(number[1])
    return found


ENERGY_CAP = 60
REFILL_SECONDS, REFILL_AMOUNT = 300, 5


def values(user) -> bytes:
    known, out = ids(), b""
    for name, column in BALANCES.items():
        if name not in known:
            continue
        entry = rpc.integer(1, known[name]) + rpc.integer(2, user[column] if column else 0)
        if name == "STAMINA":
            entry += rpc.group(3, b"".join(rpc.integer(n, v) for n, v in enumerate(
                (ENERGY_CAP, REFILL_SECONDS, REFILL_AMOUNT, int(time.time())), 1)))
        out += rpc.group(59, entry)
    return out
