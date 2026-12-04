#!/usr/bin/env python3
"""Build the arm64 FIFA Mobile 13.0.03 APK that talks to a private server.

Edits, then zipalign and sign:
  * libFIFAMobileNeon.so: backend ("fuel") base URL -> private server
  * libFIFAMobileNeon.so: RPC checksum and obfuscation settings stay off
  * libFIFAMobileNeon.so: downloaded databases are read unencrypted
  * classes.dex: Nimble director URLs (live/int/stage) -> private server
  * network_security_config.xml: allow cleartext HTTP to the server's host
  * manifest, resources, engine: application id -> com.openneon.fifamobile
Binary patches keep the original byte length.
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import zipfile
import zlib
from pathlib import Path
from urllib.parse import urlsplit

import look19
from axml import rename_manifest, rename_resources, set_debuggable, set_max_aspect
import menu_music

ROOT = Path(__file__).resolve().parent.parent
APK = ROOT / "apk" / "13" / "original.apk"
LIB = "lib/arm64-v8a/libFIFAMobileNeon.so"
BUNDLED = look19.BUNDLED
OLD = b"https://fm20.prod.fuel.ddns.ea.com"
OLD_ID = "com.ea.gp.fifamobile"
# Installed under its own id, next to any official app.
NEW_ID = "com.openneon.fifamobile"


def padded_url(base: str) -> bytes:
    url = base.rstrip("/").encode() + b"/"
    room = len(OLD) - len(url)
    if room < 0:
        raise SystemExit(f"server URL is too long ({len(url)} > {len(OLD)} bytes)")
    # Filler path segment; the server strips everything before the API route.
    return url + (b"api/fm19" * 5)[:room]


def instruction(data: bytearray, at: int, old: int, new: int, what: str):
    """Replace one instruction, checking that it is the expected one."""
    found = struct.unpack_from("<I", data, at)[0]
    if found != old:
        raise SystemExit(f"{what}: expected {old:#010x} at {at:#x}, found {found:#010x}")
    struct.pack_into("<I", data, at, new)


# RpcService "batch_checksum_enabled": both places that read the setting store
# false instead, so responses are accepted without the secret CRC.
CHECKSUM_STORES = {0x267C804: 0x3903C288, 0x267F590: 0x3903C268}   # strb w8, [this, #0xf0]
# RpcService "obfuscation_enabled": likewise forced off. Obfuscated requests use a
# multiplier that loses bits.
OBFUSCATION = {0x267C864: (0x12000008, 0x2A1F03E8),   # and w8, w0, #1  -> mov w8, wzr
               0x267F5F4: (0x12000101, 0x2A1F03E1)}   # and w1, w8, #1  -> mov w1, wzr
# sqlite3_key: EA encrypts the downloaded databases. We author them ourselves, so
# make the call succeed without installing a key and serve plain SQLite files.
SQLITE_KEY_AT = 0x16DED6C
SQLITE_KEY_HEAD = "f60f1df8f55301a9"                 # str x22, [sp, #-0x30]!; stp x21, x20, ..
RETURN_0 = (0x52800000, 0xD65F03C0)                   # mov w0, #0; ret
# The storage directory "Android/data/<id>/", the one place the engine needs the
# new id. (Its other copy of the old id finds the Java classes, which keep their
# package.) Loaded by ADRP x1 + ADD x1, then ADD x2, x1, #length for the end.
STORAGE_SITE = 0x96BC88
STORAGE_OLD = (0xF0019361, 0x91302421, 0x91008822)


def append_code(data: bytearray, blob) -> int:
    """Put blob in the unused bytes after the code segment, grow the segment over
    it and return its address (equal to the file offset)."""
    table, = struct.unpack_from("<Q", data, 0x20)
    size, count = struct.unpack_from("<HH", data, 0x36)
    loads = [table + size * i for i in range(count) if struct.unpack_from("<I", data, table + size * i)[0] == 1]
    offset, vaddr, _, filesz, memsz = struct.unpack_from("<5Q", data, loads[0] + 8)
    following = struct.unpack_from("<Q", data, loads[1] + 8)[0]
    at = (offset + filesz + 15) & ~15
    if callable(blob):                  # code that must be linked for its address
        blob = blob(at)
    if offset or vaddr or filesz != memsz or at + len(blob) > following or any(data[at:at + len(blob)]):
        raise SystemExit("no room after the code segment")
    data[at:at + len(blob)] = blob
    struct.pack_into("<2Q", data, loads[0] + 32, at + len(blob), at + len(blob))
    return at


def relocate_storage_path(data: bytearray):
    """The longer storage path does not fit in place: move it and repoint the load."""
    found = struct.unpack_from("<3I", data, STORAGE_SITE)
    if found != STORAGE_OLD:
        raise SystemExit("storage path load not found: " + " ".join(f"{w:#010x}" for w in found))
    path = f"Android/data/{NEW_ID}/".encode() + b"\0"
    at = append_code(data, path)
    pages = (at >> 12) - (STORAGE_SITE >> 12)
    struct.pack_into("<3I", data, STORAGE_SITE,
                     0x90000001 | (pages & 3) << 29 | (pages >> 2 & 0x7FFFF) << 5,   # adrp x1, page
                     0x91000021 | (at & 0xFFF) << 10,                               # add x1, x1, #low
                     0x91000022 | (len(path) - 1) << 10)                            # add x2, x1, #length


# With --skip-engine-load: do not load the match engine's data at startup
# (attribute databases, set plays, cameras, animation...). We have no files known
# to work, so nothing beyond the menus' front end can depend on it.
ENGINE_LOAD = 0x932DF0
ENGINE_LOAD_OLD = 0xF81A0FFC    # str x28, [sp, #-0x60]!
RET = 0xD65F03C0
# Root._checkBackendStartupAssetsDownloaded: the skipped loader never raises the
# event it waits for, so report the assets as present.
ASSETS_READY = 0x2456320
ASSETS_READY_OLD = 0x39478661   # ldrb w1, [this, #0x1e1]
MOV_W1_1 = 0x52800021


def patch_skip_engine_load(data: bytearray):
    instruction(data, ENGINE_LOAD, ENGINE_LOAD_OLD, RET, "engine data loader")
    instruction(data, ASSETS_READY, ASSETS_READY_OLD, MOV_W1_1, "startup asset check")


# Functions the menus call which cannot work yet (the match engine without its data,
# or a missing server reply): {address: (original instruction, name)}. Each returns 0
# at once.
NIS_PLAYBACK = 0x934D30
MENU_RETURNS = {
    NIS_PLAYBACK: (0xD101C3FF, "SetAllowedNISPlayback"),
}


# The calls (blr x9) which look up the shop pack to offer, in the top bar's widgets
# among others; they crash while the shop is empty. Each stores "none" where the
# call would have put its result (x8) instead.
PACK_LOOKUPS = (0x29F6100, 0x29F7234, 0x29F9330, 0x29FA438, 0x2A032E4, 0x2A3D51C, 0x2A3E9A0,
                0x2A47A34, 0x2A48CB8, 0x2E0DB90)
STORE_NONE = 0xF900011F                                 # str xzr, [x8]


# FE::FIFA::GameSettingsChanged: the handler fills a renderer helper that the
# render scripts' "smallobject" object creates. With the 2018 data none exists when
# a match starts, so it followed a null pointer. (The stadium one is missing too.)
SMALL_OBJECTS = 0x9FA9DC
SMALL_OBJECTS_OLD = 0xD100C3FF    # sub sp, sp, #0x30


# renderables:AddSubObject(parent, child) follows the parent even when the script
# passes none (a renderable this engine could not create): skip such a call.
ADD_SUB_OBJECT = 0x167A38C
ADD_SUB_OBJECT_OLD = 0xF94002A8     # ldr x8, [x21]
ADD_SUB_OBJECT_END = 0x167A3A0


# The "final" screen effect reads a field of a graphics handle that is always
# empty on this platform (only this one use follows it): give the field's use 1.
FINAL_EFFECT = 0xA2E1E0
FINAL_EFFECT_OLD = 0xB9401C15       # ldr w21, [x0, #0x1c]
MOV_W21_1 = 0x52800035


# On a camera change the engine switches its "offscreenimagebegin"/"...end" objects,
# which the newer scripts no longer create. Skip the switch.
OFFSCREEN = 0x9FC180            # bl <get offscreenimagebegin>
OFFSCREEN_END = 0x9FC1BC


# The screen effects' render methods all work through a graphics handle that is
# always empty on this platform and crash on it (the engine's own match never drew
# them here). Each returns at once: {method: (first instruction, effect)}.
EFFECTS = {0xA277D4: (0xFC1C0FE8, "auto exposure"), 0xA28E00: (0xD101C3FF, "bloom"),
           0xA2A1F0: (0xD10783FF, "colour cube"), 0xA2BEB0: (0xA9BE53F5, "combiner"),
           0xA2D9A4: (0xFC1D0FE8, "depth of field"), 0xA2E6E4: (0xD10283FF, "final"),
           0xA2F218: (0xF81D0FF6, "bloom pre-pass"), 0xA3018C: (0xA9BE53F5, "motion blur"),
           0xA30DC8: (0xF81E0FF4, "raindrops"), 0xA31B30: (0xF81E0FF4, "distortion"),
           0xA32000: (0xF81E0FF4, "resolver"), 0xA32FF0: (0xF81E0FF4, "vignette")}


# Player::BindNumbers: the 2018 kits do not hold the number textures this engine
# binds, and it follows the missing one. Shirts go without numbers.
BIND_NUMBERS = 0xA4F090


# The stadium's draw culls each pass's objects by their bounds, a list that is not
# filled for every pass with the 2018 stadium (it holds the allocator's 0xcd
# fill): such a pass is not drawn.
STADIUM_CULL = 0xA58498         # bl <cull>, x1 the bounds
STADIUM_CULL_END = 0xA5878C
CULL = 0x168B6A0


# The cutscenes' depth-of-field file, read after that file: skipped.
NIS_DOF = 0x1934954


# A cutscene waits in states 0-3 to be loaded, which never happens with this data,
# and the match waits for it: every cutscene job starts as finished (state 6), so
# the engine reports the sequence complete.
NIS_STATE = 0x14F5B9C           # ldr w8, [x1, #0x490]
NIS_STATE_OLD = 0xb9449028


# BatchPlayer lists the meshes of a player's model and follows each, but some are
# empty (the model is the 2018 one): skip those.
PLAYER_MESH = 0xA3609C          # ldr x8, [x0]
PLAYER_MESH_OLD = 0xF9400008
PLAYER_MESH_NEXT = 0xA361D4     # the loop's next mesh


# And its draw list takes each mesh's parts; one without a material crashes the
# sorting: leave it out.
PLAYER_PART = 0xA38480          # ldr x23, [x22] (x22 + 8: the material)
PLAYER_PART_OLD = 0xf94002d7
PLAYER_PART_NEXT = 0xA38310


# The same list reaches its sort with entries that have nothing: skip them there
# too (x20 the entry, x22 the walking pointer, x19 the entries left).
SORT_ENTRY = 0xA3856C           # ldr x8, [x0]
SORT_ENTRY_OLD = 0xF9400008
SORT_LOOP, SORT_DONE = 0xA38568, 0xA385B8


# Starting the drill gives the user's team its direction of play, and the engine
# then mirrors the drill along the pitch: the ball starts in the user's own half and
# the script resets at once. Give it the other direction.
DRILL_SIDE = 0x3954854         # and w1, w20, #1  ->  eor w1, w20, #1
# The drill's modes (5, 6) also set its service to go again whatever happened, so a
# won drill restarts for ever. Ignore that switch where the attempt is judged: a win
# ends the drill, anything else still repeats it.
DRILL_ENDS = 0x1D3F350         # cbnz w11, <repeat>
# A drill runs in engine mode 6 (VS Attack), whose rules time out the defender's
# possession a second after the opponent touches the ball: out of play, then a
# reposition. That restarted the defending drill (the only one the opponent starts
# with the ball) every couple of seconds. In a drill these rules call nothing.
VSA_CALLS = (0x1DE9DDC, 0x1DEA360, 0x1DEA690)   # each sends the time-out and OutOfPlay
VSA_CALL_OLD = 0xD10143FF       # their first instruction: sub sp, sp, #0x50
DRILL_SERVICE = 0x4B108A8       # points to a pointer to the drill service
DRILL_LOADED = 0x21670          # the service's "a drill script is loaded"
# gameplay_setCurrentGameMode turns the menus' mode into the engine's. Only engine
# modes 5 and 6 start with a drill file; Kick-Off's event runs in menu mode 2, so
# that one is made engine mode 6, in place of menu mode 1 (until the menus can be
# led to choose it themselves). gameplay_updateMatchState then names VSAGameBase.tg
# for those modes instead of the match state's drill: skip that.
DRILL_MODE = 0x9A5CD8          # cmp w0, #1
DRILL_NAME, DRILL_FROM_STATE = 0x9BCE4C, 0x9BCF5C     # the mode test after the first
# That makes every match of the event a drill. So as gameplay_updateMatchState has
# read the match state's drill block ([sp, #0x28]), set the engine mode by it: 6 with
# a drill, else what the menus' mode 2 gives unpatched (-1).
MATCH_MODE = 0x9BCE38           # ldr x8, [x19]
MATCH_MODE_OLD = 0xF9400268


# A claimed reward node: CampaignService._onRewardsClaimed closes the node's panel
# and leaves the map as it was. Before that, have it fetch the map again, as claiming
# an objective's reward does (updateChaptersAndStanzas, which asks only once for a
# campaign unless the one it last asked for, at +0x168, is forgotten).
CLAIM_CLOSE = 0x24DAB2C         # bl CampaignService.stanzaSummary
STANZA_SUMMARY = 0x24D38B4
UPDATE_STANZAS = 0x24D1608


# A trained card: PlayerLevelingService._onTrainCardComplete loads the roster again
# but not the user, so the coins and Training XP shown stay as they were, and the
# game offers training the manager can no longer pay for. Have it load the user too.
TRAINED = 0x265A8D4             # mov w22, #1, once the roster is asked for
TRAINED_OLD = 0x320003F6


# A card the app already holds is only given its new record (PlayerUserCard.
# refreshPlayerCard): the definition, and with it the design, stays the one it was made
# with, and what shows the card keeps its pictures as long as it is the same card. A
# card trained into a higher tier (see server/squad.py) so kept its old look until a
# restart. Where the record names another definition than the card's, have a new card made of it
# instead, as for one not held yet; the roster drops the old one of the same number.
# At each place that updates a card: the branch taken when there is none, where the
# card and the new record are then, and where the two ways go on.
REDEFINED = {
    # UserService, the roster loaded: the cards in a lineup, then all of them
    0x27A9480: (0x360002C0, 0x36000000, 24, 0xAA1703EA, 0x27A94D8),     # tbz w0, #0; x24; mov x10, x23
    0x27A9944: (0xB4000236, 0xB4000016, 22, 0xAA1703EA, 0x27A9988),     # cbz x22; x22; mov x10, x23
    # the card training replies with
    0x275A5C0: (0xB4000120, 0xB4000000, 0, 0xF94037EA, 0x275A5E4),      # cbz x0; x0; ldr x10, [sp, #0x68]
}


MESH_FLAGS = 0xA38300           # ldrb w9, [x8, #0x1b]: the check of each mesh of a player
MESH_NAME = 0xA360AC           # add x1, x1, #0x323: x0 is a mesh's name, x22 the player, x25 the mesh
MESH_NAME_OLD = 0x910C8C21
BUCKET = 0xA381E0              # ubfx w8, w8, #8, #4: the draw bucket of each part of a player's mesh
BUCKET_OLD = 0x53082d08
GEOMETRY = 0xA38218            # str x0, [x24, #0x10]: the geometry of a part, as it goes into a bucket
GEOMETRY_OLD = 0xf9000b00
PART_SKIPPED = None             # where a --crash-log build logs the parts left out


# Where a player's level of detail is settled, before the model's table of meshes for
# it is looked up: w28 the level, then w1 for the lookup. Always the best one.
LOD_SET = 0xA35E70              # mov w1, w28
LOD_SET_OLD = 0x2A1C03E1
LOD_ARG = 0xA35E78              # nop
LOD_ARG_OLD = 0xD503201F


def silence_vsa_calls(data: bytearray, entry: int):
    """At one of those rules' calls: if a drill is loaded, return that nothing was
    called."""
    def call(at):
        def adrp(index, target):                                    # adrp x9, target
            pages = (target >> 12) - ((at + 4 * index) >> 12)
            return 0x90000009 | (pages & 3) << 29 | (pages >> 2 & 0x7FFFF) << 5

        go = 10                                                     # index of the way on

        def to_go(index, opcode):                                   # a conditional branch there
            return opcode | (go - index) << 5

        return struct.pack("<12I",
            adrp(0, DRILL_SERVICE), 0xF9400129 | (DRILL_SERVICE & 0xFFF) // 8 << 10,    # ldr x9, [x9, service]
            to_go(2, 0xB4000009), 0xF9400129, to_go(4, 0xB4000009),     # cbz x9; ldr x9, [x9]; cbz x9
            0x91400129 | (DRILL_LOADED >> 12) << 10,                # add x9, x9, #high, lsl #12
            0x3940012A | (DRILL_LOADED & 0xFFF) << 10,              # ldrb w10, [x9, #low]
            to_go(7, 0x3400000A),                                   # cbz w10
            0x2A1F03E0, 0xD65F03C0,                                 # mov w0, wzr; ret
            VSA_CALL_OLD, branch(at + 4 * 11, entry + 4))

    at = append_code(data, call)
    instruction(data, entry, VSA_CALL_OLD, branch(entry, at), "drill VS Attack call")


def mode_by_match(data: bytearray):
    def choose(at):
        # ldr x9, [sp, #0x28]; mov w1, #6; cbnz x9, +8; mov w1, #-1; mov x0, x19;
        # ldr x8, [x19]; ldr x8, [x8, #0x1e8] (set the mode); blr x8; replaced; b back
        return struct.pack("<10I", 0xF94017E9, 0x528000C1, 0xB5000049, 0x12800001, 0xAA1303E0,
                           0xF9400268, 0xF940F508, 0xD63F0100, MATCH_MODE_OLD,
                           branch(at + 36, MATCH_MODE + 4))

    at = append_code(data, choose)
    instruction(data, MATCH_MODE, MATCH_MODE_OLD, branch(MATCH_MODE, at), "mode by match")


def map_after_claim(data: bytearray):
    def refresh(at):
        # stp x29, x30, [sp, #-48]!; stp x0, x1, [sp, #16]; str x2, [sp, #32];
        # str wzr, [x0, #0x168]; bl update; ldp x0, x1; ldr x2; ldp x29, x30; b summary
        return struct.pack("<9I", 0xA9BD7BFD, 0xA90107E0, 0xF90013E2, 0xB901681F,
                           branch(at + 16, UPDATE_STANZAS, link=True), 0xA94107E0, 0xF94013E2,
                           0xA8C37BFD, branch(at + 32, STANZA_SUMMARY))

    at = append_code(data, refresh)
    instruction(data, CLAIM_CLOSE, branch(CLAIM_CLOSE, STANZA_SUMMARY, link=True),
                branch(CLAIM_CLOSE, at, link=True), "map after claim")


def user_after_training(data: bytearray):
    def reload(at):
        # x19 the service, its +0x10 the user service (interface 0xebca3504, whose
        # method at +0x310 loads the user, as after a claimed reward):
        # stp x29, x30, [sp, #-0x30]!; ldr x0, [x19, #0x10]; str x0, [sp, #0x10]; mov w1, #0x3504
        # movk w1, #0xebca, lsl #16; ldr x8, [x0]; ldr x8, [x8, #0x78]; blr x8
        # ldr x8, [x0, #0x318]; ldr x9, [x0, #0x310]; ldr x0, [sp, #0x10]; add x0, x0, x8, asr #1
        # tbz w8, #0, 1f; ldr x8, [x0]; ldr x9, [x8, x9]; 1: str xzr, [sp, #0x18]
        # strh wzr, [sp, #0x20]; add x1, sp, #0x18; add x2, sp, #0x20; add x8, sp, #0x28
        # blr x9; ldp x29, x30, [sp], #0x30; mov w22, #1; ret
        return struct.pack("<24I",
                           0xA9BD7BFD, 0xF9400A60, 0xF9000BE0, 0x5286A081, 0x72BD7941, 0xF9400008,
                           0xF9403D08, 0xD63F0100, 0xF9418C08, 0xF9418809, 0xF9400BE0, 0x8B880400,
                           0x36000068, 0xF9400008, 0xF8696909, 0xF9000FFF, 0x790043FF, 0x910063E1,
                           0x910083E2, 0x9100A3E8, 0xD63F0120, 0xA8C37BFD, 0x52800036, 0xD65F03C0)

    at = append_code(data, reload)
    instruction(data, TRAINED, TRAINED_OLD, branch(TRAINED, at, link=True), "user after training")


def design_after_training(data: bytearray):
    for site, (old, test, card, record, new) in REDEFINED.items():
        def check(at):
            # the site's own test, to 2f; ldr x9, [card, #0x90] (its definition); cbz x9, 1f; x10 the new record
            # ldr w9, [x9, #8] (id); ldr w10, [x10, #0xc] (cardDefId); cmp w9, w10; b.ne 2f
            # 1: b on; 2: b make a new card
            return struct.pack("<10I", test | 9 << 5, 0xF9404809 | card << 5, 0xB40000C9, record,
                               0xB9400929, 0xB9400D4A, 0x6B0A013F, 0x54000041,
                               branch(at + 32, site + 4), branch(at + 36, new))

        at = append_code(data, check)
        instruction(data, site, old, branch(site, at), "design after training")


def patch_engine_data(data: bytearray):
    instruction(data, LOD_SET, LOD_SET_OLD, 0x2A1F03FC, "player level of detail")       # mov w28, wzr
    instruction(data, LOD_ARG, LOD_ARG_OLD, 0x2A1F03E1, "player level of detail (lookup)")   # mov w1, wzr
    instruction(data, DRILL_MODE, 0x7100041F, 0x7100081F, "drill mode")
    instruction(data, DRILL_SIDE, 0x12000281, 0x52000281, "drill side")
    instruction(data, DRILL_ENDS, 0x3500090b, 0xD503201F, "drill ending")
    for entry in VSA_CALLS:
        silence_vsa_calls(data, entry)
    instruction(data, DRILL_NAME, 0xF9400268, branch(DRILL_NAME, DRILL_FROM_STATE), "drill name")
    mode_by_match(data)
    def cull(at):
        # A heap pointer is 0x7_________; anything else, or an absurd count, is
        # unfilled: lsr x9, x1, #36; cmp w9, #7; b.ne skip; lsr w9, w2, #16;
        # cbnz w9, skip; bl cull; b back; skip: b end
        return struct.pack("<8I", 0xD364FC29, 0x71001D3F, 0x540000A1, 0x53107C49, 0x35000069,
                           branch(at + 20, CULL, link=True), branch(at + 24, STADIUM_CULL + 4),
                           branch(at + 28, STADIUM_CULL_END))

    at = append_code(data, cull)
    instruction(data, STADIUM_CULL, branch(STADIUM_CULL, CULL, link=True), branch(STADIUM_CULL, at),
                "stadium culling")
    def entry(at):
        # cbz x0, +12; ldr x8, [x0]; b back; add x22, x22, #64; mov x20, x22;
        # subs x19, x19, #1; b.eq +8; b loop; b done
        return struct.pack("<9I", 0xB4000060, SORT_ENTRY_OLD, branch(at + 8, SORT_ENTRY + 4), 0x910102D6,
                           0xAA1603F4, 0xF1000673, 0x54000040, branch(at + 28, SORT_LOOP),
                           branch(at + 32, SORT_DONE))

    at = append_code(data, entry)
    instruction(data, SORT_ENTRY, SORT_ENTRY_OLD, branch(SORT_ENTRY, at), "sorted entry")
    def part(at):
        # ldr x23, [x22]; ldr x10, [x22, #8]; cbz x23, +12; cbz x10, +8; b back; b next
        return struct.pack("<6I", PLAYER_PART_OLD, 0xF94006CA, 0xB4000077, 0xB400004A,
                           branch(at + 16, PLAYER_PART + 4), branch(at + 20, PART_SKIPPED or PLAYER_PART_NEXT))

    at = append_code(data, part)
    instruction(data, PLAYER_PART, PLAYER_PART_OLD, branch(PLAYER_PART, at), "player part")
    def mesh(at):
        # cbz x0, +12; ldr x8, [x0]; b back; b next
        return struct.pack("<4I", 0xB4000060, PLAYER_MESH_OLD, branch(at + 8, PLAYER_MESH + 4),
                           branch(at + 12, PLAYER_MESH_NEXT))

    at = append_code(data, mesh)
    instruction(data, PLAYER_MESH, PLAYER_MESH_OLD, branch(PLAYER_MESH, at), "player mesh")
    def finished(at):
        # mov w8, #6; str w8, [x1, #0x490]; b back
        return struct.pack("<3I", 0x528000C8, 0xB9049028, branch(at + 8, NIS_STATE + 4))

    at = append_code(data, finished)
    instruction(data, NIS_STATE, NIS_STATE_OLD, branch(NIS_STATE, at), "cutscene state")
    instruction(data, NIS_DOF, 0xd10603ff, RET, "cutscene depth of field")
    instruction(data, BIND_NUMBERS, 0xd10703ff, RET, "shirt numbers")
    for at, (old, name) in EFFECTS.items():
        instruction(data, at, old, RET, name)
    instruction(data, OFFSCREEN, branch(OFFSCREEN, 0xA49548, link=True), branch(OFFSCREEN, OFFSCREEN_END),
                "offscreen switch")
    instruction(data, FINAL_EFFECT, FINAL_EFFECT_OLD, MOV_W21_1, "final effect")
    instruction(data, SMALL_OBJECTS, SMALL_OBJECTS_OLD, RET, "small object settings")

    def cbz(words, register):           # forwards; too far to reach the engine's code itself
        return 0xB4000000 | words << 5 | register

    def stub(at):
        return struct.pack("<5I", cbz(4, 21), cbz(3, 20), ADD_SUB_OBJECT_OLD,
                           branch(at + 12, ADD_SUB_OBJECT + 4), branch(at + 16, ADD_SUB_OBJECT_END))

    at = append_code(data, stub)
    instruction(data, ADD_SUB_OBJECT, ADD_SUB_OBJECT_OLD, branch(ADD_SUB_OBJECT, at), "AddSubObject")


def patch_menu(data: bytearray, skip_engine: bool):
    map_after_claim(data)
    user_after_training(data)
    design_after_training(data)
    for at in PACK_LOOKUPS:
        instruction(data, at, 0xD63F0120, STORE_NONE, "shop pack lookup")
    for at, (old, name) in MENU_RETURNS.items():
        if at == NIS_PLAYBACK and not skip_engine:
            continue                                    # works once the engine is there
        instruction(data, at, old, RETURN_0[0], name)
        struct.pack_into("<I", data, at + 4, RETURN_0[1])


# --trace: log every resource name looked up in the manifest (tag FM19).
LOOKUP = 0x970F44               # ManifestManager lookup(this, name)
LOOKUP_OLD = 0xA9BA6FFC         # stp x28, x27, [sp, #-0x60]!
LOG_PRINT = 0x7C12C0            # __android_log_print (PLT)


def branch(at: int, target: int, link: bool = False) -> int:
    return (0x94000000 if link else 0x14000000) | ((target - at) >> 2) & 0x3FFFFFF


def patch_trace(data: bytearray):
    obj, raw = ROOT / "work" / "trace64.o", ROOT / "work" / "trace64.bin"
    subprocess.run(["clang", "--target=aarch64-linux-android", "-c", ROOT / "tools" / "trace64.s", "-o", obj], check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text", obj, raw], check=True)
    code = bytearray(raw.read_bytes())
    holes = [i for i in range(0, len(code) - 3, 4) if code[i:i + 4] == bytes(4)]
    if len(holes) < 2:
        raise SystemExit("trace code lost its branch placeholders")
    at = append_code(data, bytes(code))
    call, back = holes[:2]
    struct.pack_into("<I", data, at + call, branch(at + call, LOG_PRINT, link=True))
    struct.pack_into("<I", data, at + back, branch(at + back, LOOKUP + 4))
    instruction(data, LOOKUP, LOOKUP_OLD, branch(LOOKUP, at), "resource lookup")


# Where --crash-log reports the route to a drill, with the instructions replaced.
DRILL_STEPS = {"mode": (0x9881e8, 0xb9401008), "state": (0x9bcf5c, 0xf94017e0), "start": (0x9611a8, 0x2a0003f4), "drill": (0x3954040, 0xd10583ff),
               "service": (0x1d3ec7c, 0xb9400308), "script": (0x1d4ba58, 0xd10243ff), "scoreset": (0x26f2e28, 0xf81e0ff4), "scoreset2": (0x26f2e6c, 0xa9be53f5), "endrun": (0x26ed750, 0xa9ba6ffc), "endbool": (0x26edd50, 0xf9001bfc), "chid": (0x26ec74c, 0x910063e8), "chweek": (0x26ec768, 0xf9400d00), "chfound": (0x26ec7b0, 0xf9000268), "hudmethod": (0x2403140, 0x910ba3e8),
               "hudtype": (0x2403090, 0x71000c1f), "hudservice": (0x2403110, 0xf94002a8), "hudentry": (0x2403150, 0xf9400d00), "hudvalue": (0x240315c, 0x7100101f), "hudmatch": (0x2403164, 0xf9426a75),
               # The drill display taking the score, and the ways out of its update.
               "attin": (0x2be6598, 0xa9bd5bf7), "attcount": (0x2be6810, 0xb9400d08),
               "attdone": (0x2be6a90, 0x910143e1), "attret": (0x2be672c, 0xa94c7bf3)}


# --crash-log: install tools/crashlog.c's signal handler when the engine loads.
JNI_ONLOAD = 0xCDABB0
JNI_ONLOAD_OLD = 0xD10083FF     # sub sp, sp, #0x20
CRASH_LOG_IMPORTS = {"__android_log_print": LOG_PRINT, "sigaction": 0x7C17A0, "signal": 0x7C1460,
                     "dl_iterate_phdr": 0x7C2C10}
LUA_THROW = 0x11DA484          # luaD_throw
LUA_THROW_OLD = 0xa9be53f5     # stp x21, x20, [sp, #-0x20]!
STADIUM_NEW = 0xA5767C         # the render scripts' "stadium" constructor (same first instruction)
STADIUM_END = 0xA57528         # and its destructor
STADIUM_END_OLD = 0xF81D0FF6   # str x22, [sp, #-0x30]!
STADIUM_MADE = 0xA576B4        # after the constructor returns
STADIUM_MADE_OLD = 0xA9417BF3  # ldp x19, x30, [sp, #0x10]
PACKAGE_OPENED = 0x192FDE0     # in the animation package loader: x23 name, x0 file
FILE_STATE = 0x1EC7920         # the file system's "state of this operation" (x1)
BIG_FILE_NAME = 0x4AED2C0      # the big file its loader is on
AFTER_OPEN = 0x19343E0         # the big-file loader, "mov w8, #3" after its open
BIG_FILE_PATH = 0x4AED3C0      # the file it opens
TEXT = (0x7C2F70, 0x7C2F70 + 0x340B740)     # .text


# The graphics calls tools/crashlog.c watches: name -> PLT entry.
WATCHED = {"eglSwapBuffers": 0x7C1FA0, "glBindFramebuffer": 0x7C2070, "glClear": 0x7C20E0,
           "glDrawArrays": 0x7C2220, "glDrawElements": 0x7C2230, "glViewport": 0x7C2570,
           "glCompileShader": 0x7C2130, "glLinkProgram": 0x7C2390}
GET_PROC = 0x7C1FC0            # eglGetProcAddress


def append_zeroed(data: bytearray, size: int) -> int:
    """Grow the data segment's memory by size zeroed bytes; return their address."""
    table, = struct.unpack_from("<Q", data, 0x20)
    entry, count = struct.unpack_from("<HH", data, 0x36)
    loads = [table + entry * i for i in range(count) if struct.unpack_from("<I", data, table + entry * i)[0] == 1]
    vaddr, memsz = (struct.unpack_from("<Q", data, loads[-1] + n)[0] for n in (16, 40))
    at = (vaddr + memsz + 0xFFF) & ~0xFFF
    struct.pack_into("<Q", data, loads[-1] + 40, at + size - vaddr)
    return at


def redirect_calls(data: bytearray, targets: dict):
    """Re-point every B/BL in .text from one address to another."""
    start, end = TEXT
    words = memoryview(bytes(data[start:end])).cast("I")
    count = 0
    for i, w in enumerate(words):
        if w & 0x7C000000 == 0x14000000:
            at = start + 4 * i
            imm = (w & 0x3FFFFFF) - ((w >> 25 & 1) << 26)
            if new := targets.get(at + 4 * imm):
                struct.pack_into("<I", data, at, branch(at, new, link=bool(w >> 31)))
                count += 1
    if not count:
        raise SystemExit("no calls to redirect")


def patch_crash_log(data: bytearray):
    work = ROOT / "work"
    obj, elf, raw, script = (work / f"crashlog.{e}" for e in ("o", "elf", "bin", "ld"))
    subprocess.run(["clang", "--target=aarch64-linux-android", "-O1", "-ffreestanding", "-fPIC", "-fno-stack-protector",
                    "-fno-jump-tables", "-c", ROOT / "tools" / "crashlog.c", "-o", obj], check=True)

    stats = append_zeroed(data, 0x1000)

    def link(at):
        script.write_text("SECTIONS { . = %#x; .text : { *(.text.entry) *(.text*) *(.rodata*) } "
                          "/DISCARD/ : { *(.eh_frame*) *(.comment) *(.note*) } }\n" % at)
        symbols = dict(CRASH_LOG_IMPORTS, resume=JNI_ONLOAD + 4, lua_resume_throw=LUA_THROW + 4,
                       stadium_resume=STADIUM_NEW + 4,
                       stadium_end_resume=STADIUM_END + 4,
                       stadium_made_resume=STADIUM_MADE + 4,
                       package_resume=PACKAGE_OPENED + 4, mesh_resume=MESH_FLAGS + 4, name_resume=MESH_NAME + 4, geometry_resume=GEOMETRY + 4, part_next=PLAYER_PART_NEXT,
                       bigfile_name=BIG_FILE_NAME, gl_stats=stats, **WATCHED, eglGetProcAddress=GET_PROC,
                       bigfile_path=BIG_FILE_PATH, open_resume=AFTER_OPEN + 4,
                       **{f"{n}_resume": at_ + 4 for n, (at_, _) in DRILL_STEPS.items()})
        subprocess.run(["ld.lld", "-static", "-e", "entry", "-T", script, obj, "-o", elf,
                        *(f"--defsym={k}={v:#x}" for k, v in symbols.items())], check=True)
        sections = subprocess.run(["llvm-readelf", "-S", elf], capture_output=True, text=True, check=True).stdout
        if re.search(r"\.(data|bss|got)\b", sections):
            raise SystemExit("crash logger needs data that would not be loaded or relocated")
        subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text", elf, raw], check=True)
        return raw.read_bytes()

    at = append_code(data, link)
    symbols = subprocess.run(["llvm-nm", elf], capture_output=True, text=True, check=True).stdout
    address = {line.split()[2]: int(line.split()[0], 16) for line in symbols.splitlines()}
    global PART_SKIPPED
    PART_SKIPPED = address["part_skipped_hook"]
    redirect_calls(data, {CRASH_LOG_IMPORTS[n]: address[f"kept_{n}"] for n in ("sigaction", "signal")}
                   | {entry: address[f"watch_{n}"] for n, entry in WATCHED.items()})
    instruction(data, JNI_ONLOAD, JNI_ONLOAD_OLD, branch(JNI_ONLOAD, at), "JNI_OnLoad")
    instruction(data, LUA_THROW, LUA_THROW_OLD, branch(LUA_THROW, address["lua_hook"]), "Lua error log")
    instruction(data, STADIUM_NEW, LUA_THROW_OLD, branch(STADIUM_NEW, address["stadium_hook"]), "stadium log")
    instruction(data, MESH_FLAGS, 0x39406D09, branch(MESH_FLAGS, address["mesh_hook"]), "player mesh log")
    instruction(data, MESH_NAME, MESH_NAME_OLD, branch(MESH_NAME, address["name_hook"]), "player mesh name log")
    instruction(data, GEOMETRY, GEOMETRY_OLD, branch(GEOMETRY, address["geometry_hook"]), "part geometry log")
    instruction(data, STADIUM_END, STADIUM_END_OLD, branch(STADIUM_END, address["stadium_end_hook"]), "stadium end log")
    instruction(data, STADIUM_MADE, STADIUM_MADE_OLD, branch(STADIUM_MADE, address["stadium_made_hook"]), "stadium made log")
    instruction(data, PACKAGE_OPENED, 0xF100001F, branch(PACKAGE_OPENED, address["package_hook"]), "package log")
    instruction(data, FILE_STATE, 0xD5033BBF, branch(FILE_STATE, address["file_state"]), "file state")
    instruction(data, AFTER_OPEN, 0x320007E8, branch(AFTER_OPEN, address["open_hook"]), "after open")
    for n, (at_, old) in DRILL_STEPS.items():
        instruction(data, at_, old, branch(at_, address[f"{n}_hook"]), f"drill {n} log")


# EA's ExceptionHandlerUnix moves a thread's signal stack to a buffer of its own.
# Signals the Android runtime relies on then fail to be delivered on the game's
# main thread (SIGSEGV from the kernel, no report, random on every launch). Skip
# the call, so threads keep the signal stack Android gave them.
SIGNAL_STACK_CALL = 0x392E4B4
SIGNAL_STACK_OLD = 0x94000000 | ((0x7C2CC0 - SIGNAL_STACK_CALL) >> 2) & 0x3FFFFFF    # bl sigaltstack
MOV_W0_0 = 0x52800000


# Nimble in-app purchase notifications (catalog refreshed, purchases restored,
# transactions recovered). Their handlers use the store object without checking it
# exists, and a notification can arrive first: a null dereference during startup.
# There are no purchases here, so ignore all three.
STORE_HANDLERS = (0x98B7D0, 0x98B814, 0x98B834)
STORE_HANDLER_OLD = 0xF81F0FFE  # str x30, [sp, #-0x10]!


# ChemistryService.isChemistryUnlocked: asking for its unlock keys did not open
# chemistry on screen, so answer yes (and keep the answer in _isChemistryUnlocked).
CHEMISTRY_UNLOCKED = 0x252AFF0
CHEMISTRY_UNLOCKED_OLD = 0xD101C3FF         # sub sp, sp, #0x70
CHEMISTRY_YES = (0x52800028, 0x3900E008, 0x52800020, RET)  # mov w8, #1; strb w8, [x0, #0x38]; mov w0, #1; ret


# TeamManagement._updateCardData draws a chemistry line between two cards, and
# follows what each card's chemistry holds without checking: with nothing there for
# either ([sp, #0x10], [sp, #0x158]) leave the line out.
CHEMISTRY_LINE = 0x3399698
CHEMISTRY_LINE_OLD = 0xF941E27B             # ldr x27, [x19, #0x3c0]
CHEMISTRY_LINE_NEXT = 0x3399970             # where a pair without cards goes


def patch_chemistry(data: bytearray):
    def line(at):
        # ldr x8, [sp, #0x10]; cbz x8, +20; ldr x8, [sp, #0x158]; cbz x8, +12; b back; b skip
        return struct.pack("<7I", 0xF9400BE8, 0xB40000A8, 0xF940AFE8, 0xB4000068, CHEMISTRY_LINE_OLD,
                           branch(at + 20, CHEMISTRY_LINE + 4), branch(at + 24, CHEMISTRY_LINE_NEXT))

    at = append_code(data, line)
    instruction(data, CHEMISTRY_LINE, CHEMISTRY_LINE_OLD, branch(CHEMISTRY_LINE, at), "chemistry line")
    instruction(data, CHEMISTRY_UNLOCKED, CHEMISTRY_UNLOCKED_OLD, CHEMISTRY_YES[0], "chemistry unlock")
    struct.pack_into("<3I", data, CHEMISTRY_UNLOCKED + 4, *CHEMISTRY_YES[1:])


# OvrBanner.redraw puts the team chemistry on its flag at one of two heights (121.5
# or 149 layout units); the lower one centres it.
CHEMISTRY_NUMBER_Y = 0x2D7BD1C
CHEMISTRY_NUMBER_Y_OLD = 0xFD479101         # ldr d1, [x8, #0xf20]   (121.5)
CHEMISTRY_NUMBER_Y_LOW = 0xFD478D01         # ldr d1, [x8, #0xf18]   (149.0)


def patch_engine(data: bytes, server: str, trace: bool, skip_engine: bool, bare: bool, crash_log: bool) -> bytes:
    if data.count(OLD) != 1:
        raise SystemExit(f"expected one backend URL, found {data.count(OLD)}")
    out = bytearray(data.replace(OLD, padded_url(server)))
    if crash_log:
        patch_crash_log(out)
    if bare:                    # control build: only what the new application id needs
        relocate_storage_path(out)
        if trace:
            patch_trace(out)
        return bytes(out)
    for at, old in CHECKSUM_STORES.items():
        instruction(out, at, old, old | 31, "checksum setting")
    for at, (old, new) in OBFUSCATION.items():
        instruction(out, at, old, new, "obfuscation setting")
    if out[SQLITE_KEY_AT:SQLITE_KEY_AT + 8] != bytes.fromhex(SQLITE_KEY_HEAD):
        raise SystemExit("sqlite3_key not found at the expected offset")
    struct.pack_into("<2I", out, SQLITE_KEY_AT, *RETURN_0)
    for at in STORE_HANDLERS:
        instruction(out, at, STORE_HANDLER_OLD, RET, "store notification handler")
    instruction(out, SIGNAL_STACK_CALL, SIGNAL_STACK_OLD, MOV_W0_0, "signal stack call")
    relocate_storage_path(out)
    if skip_engine:
        patch_skip_engine_load(out)
    else:
        patch_engine_data(out)
    patch_menu(out, skip_engine)
    patch_chemistry(out)
    instruction(out, CHEMISTRY_NUMBER_Y, CHEMISTRY_NUMBER_Y_OLD, CHEMISTRY_NUMBER_Y_LOW, "chemistry number height")
    if trace:
        patch_trace(out)
    return bytes(out)


MAX_ASPECT = 3.0        # the widest screen allowed (the game said 2.1; phones are 2.2 and more)
NSC = "res/xml/network_security_config.xml"
CDN = b"http://cdn.skum.eamobile.com"
DIRECTORS = (b"https://syn-dir.sn.eamobile.com", b"https://director-int.sn.eamobile.com",
             b"https://director-stage.sn.eamobile.com")


def java_classes(apk: zipfile.ZipFile) -> set:
    """Dotted names of the classes the DEX files mention."""
    found = set()
    for name in apk.namelist():
        if re.fullmatch(r"classes\d*\.dex", name):
            found.update(m[1].decode().replace("/", ".")
                         for m in re.finditer(rb"L(com/ea/gp/fifamobile/[\w$/]+);", apk.read(name)))
    return found


# libcrashlytics JniNativeApi.nativeInit: report that it could not start. The
# reporter cannot reach anyone, and without its signal handler Android logs where
# a native crash happened.
REPORTER = "lib/arm64-v8a/libcrashlytics.so"
REPORTER_INIT = 0x13940
REPORTER_INIT_OLD = bytes.fromhex("ff8301d1e10302aa")


def patch_crash_reporter(data: bytes) -> bytes:
    if data[REPORTER_INIT:REPORTER_INIT + 8] != REPORTER_INIT_OLD:
        raise SystemExit("crash reporter init not found at the expected offset")
    return data[:REPORTER_INIT] + struct.pack("<2I", 0x52800000, 0xD65F03C0) + data[REPORTER_INIT + 8:]


def dex_strings(data: bytes):
    """Map string value -> (string index, data offset of its characters)."""
    count, table = struct.unpack_from("<II", data, 0x38)
    out = {}
    for i in range(count):
        p = struct.unpack_from("<I", data, table + 4 * i)[0]
        while data[p] & 0x80:
            p += 1
        p += 1
        out[data[p:data.index(0, p)]] = (i, p)
    return out


def patch_dex(data: bytes, server: str) -> bytes:
    """Point the director at the server.

    DEX string tables must stay sorted, so the https director strings cannot be
    rewritten to http. Instead the (unused afterwards) CDN string is rewritten,
    which keeps its sort position, and const-string instructions that load a
    director URL are redirected to it.
    """
    url = server.rstrip("/").encode()
    if len(url) > len(CDN):
        raise SystemExit("server URL is too long for the DEX slot")
    new = url + (b"/syndir" * 5)[:len(CDN) - len(url)]
    strings = dex_strings(data)
    ordered = sorted(strings, key=lambda k: strings[k][0])
    cdn_index, cdn_offset = strings[CDN]
    if not ordered[cdn_index - 1] < new < ordered[cdn_index + 1]:
        raise SystemExit(f"{new!r} would break DEX string ordering")
    buf = bytearray(data)
    buf[cdn_offset:cdn_offset + len(CDN)] = new
    for director in DIRECTORS:
        index = strings[director][0]
        # const-string vAA, string@BBBB (0x1a) or the 32-bit "jumbo" form (0x1b);
        # instructions are 16-bit aligned.
        hits = [(m.start() + 2, width) for opcode, width in ((b"\x1a", "<H"), (b"\x1b", "<I")) if index >> 16 == 0 or width == "<I"
                for m in re.finditer(opcode + b"." + re.escape(struct.pack(width, index)), data, re.S)
                if m.start() % 2 == 0]
        if not hits:
            raise SystemExit(f"no code reference to {director!r}")
        for at, width in hits:
            struct.pack_into(width, buf, at, cdn_index)
    buf[12:32] = hashlib.sha1(buf[32:]).digest()
    struct.pack_into("<I", buf, 8, zlib.adler32(buf[12:]))
    return bytes(buf)


def patch_nsc(data: bytes, server: str) -> bytes:
    host = urlsplit(server).hostname.encode()
    old = b"\x0c\x0ceamobile.com\0"
    if len(host) > 12 or data.count(old) != 1:
        raise SystemExit("cannot add the server host to the network security config")
    new = bytes([len(host)]) * 2 + host + b"\0"
    return data.replace(old, new.ljust(len(old), b"\0"))


def look_of_19():
    """{path in the APK: data} for 19's launcher icon and the art on the bundled
    loading screen."""
    return {**look19.icons(), **{BUNDLED + ident: data for ident, data in look19.images().values()}}


def find_build_tools():
    """$ANDROID_BUILD_TOOLS, tools/build-tools.path, the Android SDK, or PATH."""
    if env := os.environ.get("ANDROID_BUILD_TOOLS"):
        return env
    local = ROOT / "tools" / "build-tools.path"
    if local.is_file():
        return local.read_text().strip()
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if sdk := os.environ.get(var):
            versions = sorted(Path(sdk, "build-tools").glob("*"),
                              key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])
            if versions:
                return versions[-1]
    if found := shutil.which("zipalign"):
        return Path(found).parent
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--server", default="http://127.0.0.1:8019",
                    help="server base URL (default: localhost, reached via adb reverse)")
    ap.add_argument("--build-tools", default=find_build_tools(),
                    help="Android SDK build-tools directory (zipalign, apksigner)")
    ap.add_argument("--trace", action="store_true", help="log resource lookups to logcat (needs clang)")
    ap.add_argument("--skip-engine-load", dest="skip_engine_load", action="store_true",
                    help="do not load the match engine's data (matches crash; startup ends in a connection error)")
    ap.add_argument("--load-engine", dest="skip_engine_load", action="store_false",
                    help="the default; kept so older command lines still work")
    ap.add_argument("--bare", action="store_true",
                    help="control build: new id and server address only, no changes to engine behaviour")
    ap.add_argument("--crash-log", action="store_true",
                    help="log native crashes (address and call chain) to logcat (needs clang, lld)")
    ap.add_argument("--debuggable", action="store_true",
                    help="let adb attach to the app (for tools/crashtrace.sh)")
    args = ap.parse_args()
    if not args.build_tools:
        raise SystemExit("Android build-tools not found; pass --build-tools")
    if not APK.is_file():
        raise SystemExit(f"put your FIFA Mobile 13.0.03 (arm64-v8a) APK at {APK.relative_to(ROOT)}")
    (ROOT / "work").mkdir(exist_ok=True)

    out = ROOT / "work" / "fm19-private-64.apk"
    unsigned = ROOT / "work" / "unsigned.apk"
    aligned = ROOT / "work" / "aligned.apk"
    keystore = ROOT / "tools" / "debug.keystore"

    with zipfile.ZipFile(APK) as src, zipfile.ZipFile(unsigned, "w") as dst:
        classes = java_classes(src)
        replaced = look_of_19()
        for info in src.infolist():
            if info.filename.startswith("META-INF/") and info.filename.endswith((".SF", ".DSA", ".RSA", ".MF")):
                continue
            data = replaced.pop(info.filename, None) or src.read(info)
            if info.filename == LIB:
                data = patch_engine(data, args.server, args.trace, args.skip_engine_load, args.bare,
                                    args.crash_log)
            elif info.filename == REPORTER:
                data = patch_crash_reporter(data)
            elif info.filename == "classes.dex":
                data = patch_dex(data, args.server)
            elif info.filename == NSC:
                data = patch_nsc(data, args.server)
            elif info.filename == "AndroidManifest.xml":
                data = menu_music.hook_manifest(rename_manifest(data, OLD_ID, NEW_ID, classes))
                data = set_max_aspect(data, MAX_ASPECT)
                if args.debuggable:
                    data = set_debuggable(data)
            elif info.filename == "resources.arsc":
                data = rename_resources(data, OLD_ID, NEW_ID)
            dst.writestr(info, data)
        for name, data in replaced.items():             # files this APK did not have
            dst.writestr(name, data, zipfile.ZIP_DEFLATED)
        dst.writestr(menu_music.dex_name(src.namelist()),
                     menu_music.build_dex(Path(args.build_tools), args.server), zipfile.ZIP_DEFLATED)
        # Local fonts that our interface files name by file name. Not distributed.
        for font in sorted((ROOT / "fonts").glob("*.ttf")):
            for folder in ("assets", "assets/project/published/fonts"):   # 12.4, 13.0
                dst.writestr(f"{folder}/{font.name}", font.read_bytes(), zipfile.ZIP_DEFLATED)

    bt = Path(args.build_tools)
    if not keystore.exists():
        subprocess.run(["keytool", "-genkeypair", "-keystore", keystore, "-storepass", "android",
                        "-keypass", "android", "-alias", "fm19", "-keyalg", "RSA", "-keysize", "2048",
                        "-validity", "10000", "-dname", "CN=FM19 private"], check=True)
    subprocess.run([bt / "zipalign", "-f", "-p", "4", unsigned, aligned], check=True)
    subprocess.run([bt / "apksigner", "sign", "--ks", keystore, "--ks-pass", "pass:android",
                    "--out", out, aligned], check=True)
    unsigned.unlink()
    aligned.unlink()
    print(f"{out}\nid {NEW_ID}, backend -> {padded_url(args.server).decode()}")


if __name__ == "__main__":
    main()
