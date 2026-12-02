"""The released drills' scripts (v1_sglibs_*) made to run on 13.0, whose Lua is 5.3.

They are Lua source, each byte combined (xor) with a 15392-byte key that the engine
library holds; the key is read from the library, never stored here."""
import os
import re

KEY_AT, KEY_SIZE = 0x497189C, 15392
# Lua 5.3 dropped these; the base script, which includes the others, restores them.
SHIM = (b"math.pow = math.pow or function(x, y) return x ^ y end\n"
        b"math.atan2 = math.atan2 or math.atan\n"
        b"unpack = unpack or table.unpack\n"
        b"loadstring = loadstring or load\n"
        b"table.getn = table.getn or function(t) return #t end\n"
        b"table.maxn = table.maxn or function(t)\n"
        b"  local n = 0\n"
        b"  for k in pairs(t) do if type(k) == 'number' and k > n then n = k end end\n"
        b"  return n\n"
        b"end\n"
        b"math.log10 = math.log10 or function(x) return math.log(x, 10) end\n")
# 13.0 keeps the events it has seen over a drill's reset, so a shot taken before it
# still counts after and the drill resets again at once, for ever. Events from before
# the latest reset are reported as never having happened. (Added to the library.)
FORGET = (b"\nlocal eventAge, resetLibrary, resetAt = lxGetTimeSinceEvent, lib_OnReset, nil\n"
          b"function lib_OnReset(...)\n"
          b"  resetAt = lxGetGameTicks()\n"
          b"  return resetLibrary(...)\n"
          b"end\n"
          b"function lxGetTimeSinceEvent(...)\n"
          b"  local age = eventAge(...)\n"
          b"  if resetAt and age >= 0 and age >= lxGetGameTicks() - resetAt then return -1 end\n"
          b"  return age\n"
          b"end\n")
# With FM19_DRILL_LOG set, what the scripts print reaches a --crash-log build's log
# (it records every Lua error, caught ones too).
SAY = (b"\nfunction printa(val)\n"
       b"  local at = ''\n"
       b"  pcall(function()\n"
       b"    local function p(v) return string.format('(%.1f %.1f %.1f)', v.x, v.y, v.z) end\n"
       b"    local info = m_fieldInfo and m_fieldInfo.halfLength or 0\n"
       b"    at = ' tick ' .. tostring(lxGetGameTicks()) .. ' shot ' .. tostring(lxGetTimeSinceEvent(10, GameEvent.SHOT_FACT)) .. ' half ' .. tostring(info) .. ' ball ' .. p(lxGetBallPos(BallId.BALL0))\n"
       b"    for _, n in ipairs({1, 18}) do at = at .. ' p' .. n .. ' ' .. p(lxGetPlayerPos(n)) end\n"
       b"    for n = 0, 4 do pcall(function() at = at .. ' prop' .. n .. ' ' .. p(lxGetPropPos(n)) end) end\n"
       b"  end)\n"
       b"  pcall(error, 'say ' .. tostring(val) .. at, 0)\n"
       b"end\n"
       b"local shoot = lxPlayerStep_Shot\n"
       b"function lxPlayerStep_Shot(...)\n"
       b"  if lxGetGameTicks() % 10 == 0 then printa('SHOOTING') end\n"
       b"  return shoot(...)\n"
       b"end\n")
# Also with it set: who ends an attempt, the script or the engine. (Added to the base.)
WHY = (b"\nlocal asked, triggered, told = JuegoShouldReset, JuegoOnResetTriggered, false\n"
       b"local function ages()\n"
       b"  return ' shot18 ' .. tostring(lxGetTimeSinceEvent(18, GameEvent.SHOT_FACT)) .. ' touch1 ' .. tostring(lxGetTimeSinceEvent(1, GameEvent.BALLTOUCH))\n"
       b"    .. ' save ' .. tostring(m_lastSaveEval and m_lastSaveEval.playerId) .. '/' .. tostring(m_lastSaveEval and m_lastSaveEval.successful)\n"
       b"end\n"
       b"function JuegoShouldReset(...)\n"
       b"  local answer = asked(...)\n"
       b"  if answer and not told then told = true pcall(function() printa('SCRIPT ASKS RESET' .. ages()) end) end\n"
       b"  if not answer then told = false end\n"
       b"  return answer\n"
       b"end\n"
       b"function JuegoOnResetTriggered(...)\n"
       b"  pcall(function() printa('RESET TRIGGERED, script asked ' .. tostring(_juegoState.mShouldReset) .. ages()) end)\n"
       b"  return triggered(...)\n"
       b"end\n")
# A backslash 5.1 ignored and 5.3 rejects.
ESCAPE = re.compile(rb'(?<!\\)((?:\\\\)*)\\(?![abfnrtvxzu0-9\\"\'\r\n])')


def combine(data: bytes, key: bytes) -> bytes:
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def finish(data: bytes) -> bytes:
    """A drill file (plain XML) that gets to its end: 13.0 resets after a goal well
    within the four seconds the tutorials celebrate before declaring the win, and
    the reset abandons the celebration (240 ticks dribbling, 250 shooting, 300
    passing)."""
    data = re.sub(rb"\(wait_ticks [23]\d\d\)", b"(wait_ticks 2)", data)
    # Count attempts only: with a time limit too, 13.0 shows the time and leaves the
    # attempts empty (the released drill showed attempts). Nor reset on "no time".
    data = data.replace(b'mTimeLimitCheck="1"', b'mTimeLimitCheck="0"')
    return data.replace(b"(== (lxGetSkillGameTimeRemaining) 0)", b"(== 1 0)")


def repair(name: str, data: bytes, library: bytes) -> bytes:
    """The script as it is to be served."""
    key = library[KEY_AT:KEY_AT + KEY_SIZE]
    source = combine(data, key)
    if b"function" not in source:
        raise SystemExit(f"{name}: not a script under the expected key")
    fixed = ESCAPE.sub(rb"\1", source)
    if name.endswith("SG_SKILLGAME_BASE"):
        fixed = SHIM + fixed
        if os.environ.get("FM19_DRILL_LOG"):
            fixed += WHY
    if name.endswith("SG_LIBRARY"):
        fixed += FORGET
    if name.endswith("SG_UTIL") and os.environ.get("FM19_DRILL_LOG"):
        fixed += SAY
    return combine(fixed, key) if fixed != source else data
