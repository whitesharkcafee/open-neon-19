#!/usr/bin/env python3
"""Fit the newer game's render scripts to 13.0's engine.

The scripts (Lua 5.3 bytecode, 4-byte int/size_t/integer/number, packed in one
archive) call settings methods 13.0 does not offer, and stop at the first. Each
such call is rewritten in place into a fixed value of the same size, so nothing
else in the archive moves.
"""
import struct
import sys

# method -> the value the rewritten call yields
STUBS = {b"GetBESettingInt": 0, b"GetBECurrentLOD": 0, b"GetBERecommendLOD": 0,
         b"GetSettingInt": 0, b"GetSettingBool": False, b"IsFeatureAvailable": False,
         b"SetDRRScaleInfo": None,                 # None: the call is dropped
         b"SetGDRRScale": None, b"CreateDefaultBufferSize": None,
         b"GetCurrentSku": 0, b"GetGPUScore": 0,
         b"GetHomeTeamId": 0, b"GetAwayTeamId": 0, b"GetHomeTeamId4Ref": 0, b"GetAwayTeamId4Ref": 0,
         b"SetKitsSelection": None, b"SetRefKitsSelection": None,
         b"AddPassSwitch": 0, b"AddPassToPassSwitch": None}
HEADER = b"\x1bLua\x53\x00\x19\x93\r\n\x1a\n\x04\x04\x04\x04\x04"
MOVE, LOADK, LOADBOOL, GETTABUP, NEWTABLE, SELF, SUB, LEN = 0, 1, 3, 6, 11, 12, 14, 28
CALL, TAILCALL, RETURN = 36, 37, 38
# The detail level is one of these strings; used where the function names one.
LEVELS = {b"GetBECurrentLOD", b"GetBERecommendLOD"}
# The highest level the function names; if it only names low ones, a value equal to
# none of them, which takes the higher-detail branch.
LEVEL = (b"BELevelHigh", b"BELevelMedium")
# The scripts' object counts the engine keeps in fixed tables: more would run into
# the next table (sle number 156 landed on the first stadium).
CAPACITY = {b"nsles": 150, b"nplayers": 33}     # 33 x 10 accessories end where the balls start
SETTABLE = 10
GETTABLE = 7
# Globals this engine does not set, each only a loop's limit: make the loop empty.
LIMITS = {b"MaxFlashAdboardAssetsNum", b"MaxFlashDecalAssetsNum"}
FORPREP, EQ = 40, 31
# Settings read as off: a kit painted at run time from the team's colours, which
# this engine cannot generate (it shows a test pattern); the ready kit is used.
OFF = (b"useTextureComposition",)
# The scene is drawn into a scaled off-screen buffer (the "drr" object, around the
# main pass) that only the final screen effect copies to the screen. The engine
# cannot run that effect, so the buffer is not used: the scene is drawn straight
# to the screen. {pass the call adds it to}
OFFSCREEN_SCENE = (b"mainpassbegin", b"mainpassend")


def instruction(op, a, b=0, c=0):
    return op | a << 6 | c << 14 | b << 23


class Chunk:
    def __init__(self, data, at, stubs):
        self.data, self.at, self.stubs, self.done = data, at, stubs, []

    def int(self):
        value = struct.unpack_from("<I", self.data, self.at)[0]
        self.at += 4
        return value

    def byte(self):
        self.at += 1
        return self.data[self.at - 1]

    def string(self):
        size = self.byte()
        if size == 0xFF:
            size = self.int()
        if not size:
            return None
        self.at += size - 1
        return bytes(self.data[self.at - size + 1:self.at])

    def function(self):
        self.string()
        self.at += 8 + 3
        count = self.int()
        code, self.at = self.at, self.at + 4 * count
        constants, integers = [], {}
        for _ in range(self.int()):
            kind = self.byte()
            if kind in (4, 0x14):
                constants.append(self.string())
                continue
            if kind == 0x13:
                integers[len(constants)] = self.at
            self.at += {0: 0, 1: 1, 3: 4, 0x13: 4}[kind]
            constants.append(None)
        self.limit(code, count, constants, integers)
        self.rewrite(code, count, constants)
        upvalues = self.int()
        self.at += 2 * upvalues
        for _ in range(self.int()):
            self.function()
        lines = self.int()
        self.at += 4 * lines
        for _ in range(self.int()):
            self.string()
            self.at += 8
        for _ in range(self.int()):
            self.string()

    def limit(self, code, count, constants, integers):
        """Lower the counts in table.name = <constant> to the engine's capacity."""
        for word in struct.unpack_from(f"<{count}I", self.data, code):
            key, value = word >> 23, word >> 14 & 511
            if word & 63 != SETTABLE or not key & 256 or constants[key & 255] not in CAPACITY:
                continue
            most = CAPACITY[constants[key & 255]]
            if value & 256 and (at := integers.get(value & 255)) is not None:
                if struct.unpack_from("<i", self.data, at)[0] > most:
                    struct.pack_into("<i", self.data, at, most)
                    self.done.append(constants[key & 255].decode())

    def rewrite(self, code, count, constants):
        words = list(struct.unpack_from(f"<{count}I", self.data, code))
        # No spectators: the training ground has none, and only drills run so far.
        # The function that builds the crowd returns at once.
        if b"crowd_body.fx" in constants and count > 100:
            words[0] = instruction(RETURN, 0, 1)
            self.done.append("no crowd")
        # The two small functions naming the kit's textures choose the generated ones
        # when the flag is 1, whoever set it: never (the test before the jump goes).
        if count < 20 and b"useTextureComposition" in constants:
            for i, word in enumerate(words):
                if word & 63 == EQ:
                    words[i] = instruction(MOVE, 1, 1)
                    self.done.append("ready kit")
        for i, word in enumerate(words):
            if word & 63 == CALL:                   # ContextAddRenderable(pass, drr, ...)
                loaded = [constants[w >> 14] for w in words[max(i - 8, 0):i] if w & 63 == LOADK
                          and w >> 14 < len(constants)]
                fields = [constants[w >> 14 & 255] for w in words[max(i - 8, 0):i] if w & 63 == GETTABLE
                          and w >> 14 & 256]
                if b"drr" in fields and any(name in loaded for name in OFFSCREEN_SCENE):
                    words[i] = instruction(MOVE, word >> 6 & 255, word >> 6 & 255)
                    self.done.append("scene to screen")
                    continue
            if (word & 63 == GETTABUP and word >> 14 & 256 and constants[word >> 14 & 255] in LIMITS
                    and words[i + 2] & 63 == FORPREP and words[i + 2] >> 6 & 255 == (word >> 6 & 255) - 1):
                before = words[i - 1]               # LOADK of the loop's start, 1
                a = word >> 6 & 255
                if before & 63 != LOADK or before >> 6 & 255 != a - 1 or before >> 14 > 255:
                    raise ValueError("a missing global is not a plain loop limit")
                one = 256 | before >> 14
                words[i] = instruction(SUB, a, one, one)        # 1 - 1
                self.done.append(constants[word >> 14 & 255].decode())
                continue
            op, a, c = word & 63, word >> 6 & 255, word >> 14 & 511
            if op != SELF or not c & 256:
                continue
            name = constants[c & 255]
            if name in self.stubs:
                value = self.stubs[name]
            elif any(w & 63 == LOADK and w >> 14 < len(constants) and constants[w >> 14] in OFF
                     for w in words[i + 1:i + 3]):
                name, value = constants[words[i + 2] >> 14], 0      # settings:GetInt(name)
            else:
                continue
            j = next(j for j in range(i + 1, count)
                     if words[j] & 63 in (CALL, TAILCALL) and words[j] >> 6 & 255 == a)
            kind, results = words[j] & 63, words[j] >> 14 & 511
            if kind == CALL and results not in (1, 2):
                raise ValueError(f"{name}: call keeps {results - 1} results")
            # SELF makes the value's start, the CALL completes it.
            level = next((constants.index(s) for s in LEVEL if name in LEVELS and s in constants), None)
            if level is not None:
                first, second = LOADK | a << 6 | level << 14, instruction(MOVE, a, a)
            elif value is None:
                if kind != CALL or results != 1:
                    raise ValueError(f"{name}: its result is used")
                first = second = instruction(MOVE, a, a)
            elif value is False or value is True:
                first, second = instruction(LOADBOOL, a, int(value)), instruction(MOVE, a, a)
            elif value == 0:                    # 0 without a constant: the length of {}
                first, second = instruction(NEWTABLE, a), instruction(LEN, a, a)
            else:
                raise ValueError(f"no instructions for {value!r}")
            words[i], words[j] = first, second
            if kind == TAILCALL:                # return the value instead
                words[j + 1] = instruction(RETURN, a, 2)
            self.done.append(name.decode())
        struct.pack_into(f"<{count}I", self.data, code, *words)


def patch(data: bytes, stubs=STUBS):
    """(patched bytes, [names of the calls rewritten])."""
    out, done, at = bytearray(data), [], data.find(HEADER)
    while at >= 0:
        chunk = Chunk(out, at + len(HEADER) + 8 + 1, stubs)     # test values, upvalue count
        chunk.function()
        done += chunk.done
        at = data.find(HEADER, chunk.at)
    return bytes(out), done


if __name__ == "__main__":
    patched, done = patch(open(sys.argv[1], "rb").read())
    print(len(done), {n: done.count(n) for n in done})
