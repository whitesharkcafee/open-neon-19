# FM19 (12.4.02) private server effort

Goal: make the defunct 2019 Android game launch and be playable against a local
server.

This repository holds only original tooling and notes. It contains no game files:
bring your own APK. Not affiliated with or endorsed by EA or FIFA.

## Status (2026-11-26): reaches the login screen and age gate; not playable

| Step | State |
|---|---|
| Original APK runs on Waydroid (x86_64 + libhoudini) | works, stops at "Network required" |
| EA Nimble SDK: environment, device id, token check, persona | answered |
| Backend RPC and `game/system/settings` | answered and applied |
| Content manifest and downloads | works with a manifest we write |
| Match engine data | **skipped** by the build; none of it is usable yet |
| Configuration files, language and player databases | pass, mostly with empty stand-ins |
| Loading screen | completes |
| Login screen | **shown**, with a recreated "tap to play" button |
| Age gate (after the tap) | opens, but without text or most artwork |
| Account creation or login, menus, squad | not reached |
| Matches | blocked on engine data |

With `--load-engine` startup stops at the attribute database: an empty
file hangs the loader, and the newer game's (64-bit) one crashes it. Newer
animation packs have not been seen being parsed.

Nimble replies were tested on an install that still held an anonymous token; a
fresh install may call further identity routes.

## This branch: 64bit-mimic

Ports the project to the arm64 FIFA Mobile 13.0.03 (FIFA 20 season, version code
30157), installed as `com.openneon.fifamobile`, with the aim of making it look
and behave like 19. Everything below the next section still describes 12.4.02
unless noted here.

* Put the APK at `apk/13/original.apk`. With `apk/original.apk` (12.4.02) also
  present, the loading and login screens keep 20's layout with 19's art, both
  bundled in the built APK and served as content (`tools/look19.py`). The app
  also takes 19's launcher icon. Other textures are still mostly blank;
  12.4.02 bundles about 600 images under random names, to be matched to the
  names the game asks for (contact sheets make that practical).
* Extract the engine for the analysis tool:
  `unzip apk/13/original.apk lib/arm64-v8a/libFIFAMobileNeon.so` and move it to
  `work/v13/lib/`. `tools/elf64.py` reads it; the other decompiler and startup
  trace tools are still 32-bit only.
* One server serves both games: it reads the client's version from the request
  that asks for settings and points it at that version's content
  (`server/content/12/` or `13/`). Publish each with
  `tools/gather_content.py --game 12` or `13` (the default). Files that differ
  between versions go in `content/12/` and `content/13/`. `FM19_GAME=12
  tools/run.sh` launches a 12.4.02 build made on `main`.
* Build: `python3 tools/build_apk.py` (loads the engine's data, which matches need; `--skip-engine-load` leaves it out), then install
  `work/fm19-private-64.apk`. `tools/run.sh 75 --install` does it for Waydroid.
  `--trace` logs resource lookups.
* State (2026-11-26), on an arm64 phone (Android 16): 19's art on the loading
  screen, the tap-to-play button, the age gate, and our `system/session/create`
  reply is requested and sent. After that the client sits on a loading spinner:
  **next**. Many textures are blank. The empty player databases
  (`db_PLAYER_*`, with the `players` and `playerCards` tables that 13.0 queries
  but no longer declares) are what let loading finish.
* Waydroid runs the same build but shows a black screen, and some launches there
  still abort, so use hardware for anything visual.

### Native crashes (13.0.03)

Two faults made most launches die on an arm64 phone; both are patched, after
which 20 of 20 launches stayed up (before: about a third crashed or worse).

* The engine's `ExceptionHandlerUnix` calls `sigaltstack` with its own buffer.
  The Android runtime's routine SIGSEGV on the main game thread then could not be
  delivered (`si_code` 128) and the kernel killed the process, with no report.
* Nimble purchase notifications can arrive before the store object exists.

To find the next one: build with `--debuggable`, install, then
`tools/crashtrace.sh 10` (attaches `tools/crashtrace.c` through `run-as` and
saves registers and call chains to `work/crash/`). Reports with fault address 0
in `jit-cache` or `libart.so` are the runtime's own and harmless; read the last
one before the death. Rebuild without `--debuggable` afterwards.

## Setup

* Put the 12.4.02 APK at `apk/original.apk`.
* Android SDK build-tools (`zipalign`, `apksigner`): set `ANDROID_BUILD_TOOLS`,
  or write the directory into `tools/build-tools.path`.
* A JDK (`keytool`), ADB, and Waydroid with ARM translation.
* `clang` and LLVM binutils, only for the `--trace` and `--hook` builds.

## Use

    python3 tools/build_apk.py --trace                      # current working build
    tools/run.sh 40 --install           # first time; later just tools/run.sh

* The game reaches the server at `127.0.0.1:8019` through `adb reverse`, which
  works even when a host firewall drops Waydroid-to-host traffic.
* Replacing an original install needs `adb uninstall com.ea.gp.fifamobile` first
  (different signing key).
* The first ADB connection to Waydroid must be allowed in its on-screen dialog.
* `run.sh` keeps a running server; stop it after changing server code. Response
  files are re-read on every request.
* The APK is armeabi-v7a only. 64-bit-only phones cannot run it.

## Content

    adb logcat -d -s FM19:I > work/trace.log      # from a --trace build
    tools/gather_content.py work/trace.log        # collect files, write manifest
    tools/run.sh 45                               # run again, repeat

`gather_content.py` supplies every requested name from, in order: files written
by hand (`content/` in git, `work/content/custom/` locally), the 2019 APK
(including a language database built from its bootstrap text), a newer game's
files (`ref27/`, with `content/system_config_additions.xml` merged into the
system config), or a generated stand-in (blank image, empty XML, empty database
with the tables from the client's SQL). `work/content/origin.json` records what
came from where. A `custom/` folder left from earlier runs holds empty engine
files.

A blank configuration file usually crashes its parser, so for an unknown
`xml_` name the script reads that parser in `decomp/src/` and writes the
elements it expects, empty. Where that is not enough, follow `parseXML` and put
a file in `content/`. Without the decompilation these stand-ins are bare and
startup will crash.

The language database is `db_<LOCALE>` with `(id TEXT, data TEXT)` in a table of
the same name.

Manifest (`server/content/manifest-<crc>.db`, plain SQLite):

    resources(name TEXT PRIMARY KEY, src TEXT, length INTEGER, crc INTEGER)

* Settings `pf_manifest_url_db`, `manifest_crc` (CRC32 as a **signed** number)
  and `manifest_paths` (download base) must be set.
* The file name must change with the content, or the client keeps its copy.
* Game 12 fails with "resource download error" when it finds the manifest it
  cached last launch, so the server publishes a fresh one every time
  `system/settings` is asked for (`FM19_REPUBLISH=1` does this for 13 as well).
* Game 13 is kept on one manifest, and `manifest_cache_keepalive` (365d, in
  `server/data/settings.json`) stops it discarding its content cache
  (`files/cache`), so a relaunch downloads nothing and My Team no longer flashes
  oversized cards while portraits load. After the manifest changes (an editor
  publish) the first launch reuses the cache but must stay open 20+ seconds for
  the client to write its index; an empty cache downloads everything once.
* `tools/build_apk.py` raises the manifest's `android.max_aspect` from 2.1 to 3.0,
  without which Android letterboxes the game on screens wider than 2.1:1.

## Events, their maps and the editor

`content/events.json` holds the events the menu opens (so far Kick-Off): each has
chapters (a map picture, its size in 256 pixel tiles, a line colour) and each
chapter has nodes in the order they open. A node is a place on the map: where it
stands, its kind (`type`) and what that kind asks for. Ids (of events, chapters and
nodes) are used once in the whole file and stay with what they name for good,
since progress is saved under a node's id. The head of `server/events.py` describes
every field. Edit the file by hand or in the browser:

```sh
tools/event_editor.py      # http://127.0.0.1:8020
```

The editor picks an event and a chapter, and edits nodes, chapters and events. Its
Store tab edits what the store sells (`content/store.json`): categories, and packs
with their name, store picture, opening pack, price (in coins, FIFA Points or gems,
or either of two, each on its own button), players (filtered, chosen or
none) and extra items. The server follows a saved file at once. Rewards listed on a node's panel, energy costs,
texts and card pictures are files the game downloads: "Save & publish" (or
`tools/gather_content.py --game 13`) rebuilds them, and the game picks them up
when restarted. Only the shooting drill has been played through so far.

### Manager levels

The XP each level takes and how the energy cap grows are the original game's
(`xml_XP_LEVEL_CONFIG`; a new manager's cap is 60). Reaching a level raises it,
shows the game's level-up alert and pays what `content/levels.json` lists, in a
level-up pack (`server/levels.py`). The rewards are this project's own: the
editor's Levels tab sets what every level gives and any level's own list. Player
cards given this way need "Save & publish", as does the level-up pack the first time.

### Training and Icon cards

Cards are trained with Player XP items or benched cards (`server/training.py`). A
trained card takes the background of its new rating (bronze, silver at 60, gold at
70, elite at 80, master at 90, dark blue at 100): the card layouts choose it, as they
choose the colour of the writing (`tier_fronts` in `tools/gather_content.py`). An
Icon turns master through another definition of it (`squad.shown`).
Icons draw their whole card as one picture, which `tools/fetch_portraits.py --icons`
fetches for all of them. Where the content server has only an Icon's master picture,
`gather_content.py` makes the red elite one from it and another Icon's red card.

How it fits together:

| Part | Holds |
|---|---|
| `server/events.py` | the file: loading, lookups (`find`, `locate`, `placements`), checks, saving |
| `server/nodes/` | one class per kind of node (`drill`, `match`, `player`, `pack`, `locked`): its settings, stanza fields, rewards, what starting or claiming it does |
| `server/campaigns.py` | the wire format of campaigns, chapters and maps, for any event |
| `server/matches.py` | what every match has (`Play`); a kind adds what is its own |
| `server/packs.py` | the card packs rewards come in |
| `server/routes.py` | which function answers which call of `game/batch` |

To add a kind of node (a penalty shootout, a match, a pack to open), write a class
like `server/nodes/player.py`, give it `fields` and the methods it needs, and import
it in `server/nodes/__init__.py`. The editor builds its form from `fields`, the
checks of the file apply to it, and nothing else needs to know it. To add an event,
add it in the editor (or the file): a new map needs its picture tiles in
`content/art.json`, and a different reward pack a row in `server/packs.py`. The main
menu's centre tile opens the event marked `featured`; the others are served to the
client but have no tile of their own yet.

Tests (no game files needed): `python3 -m unittest discover tests`.

## What the build changes in the APK

| File | Change |
|---|---|
| `libFIFAMobileNeon.so` | backend URL points to the server |
| `libFIFAMobileNeon.so` | RPC response checksum verifier returns true |
| `libFIFAMobileNeon.so` | RPC obfuscation flag is forced off |
| `libFIFAMobileNeon.so` | `sqlite3_key` does nothing, so databases are plain SQLite |
| `libFIFAMobileNeon.so` | with `--skip-engine-load`: the engine data loader returns at once |
| `libFIFAMobileNeon.so` | with `--skip-engine-load`: startup is told the engine's startup assets are ready |
| `classes.dex` | Nimble director URLs point to the server |
| `libcrashlytics.so` (13.0.03 branch) | the native crash reporter does not start |
| engine (13.0.03 branch) | EA's crash handler no longer replaces a thread's signal stack |
| engine (13.0.03 branch) | three in-app-purchase notification handlers return at once |
| `network_security_config.xml` | cleartext HTTP allowed to the server host |

## Interface files and text

`content/art.json` maps names the client asks for to images the 12.4.02 APK
bundles under random file names (used for both versions). To find out what a
screen draws where, set `FM19_PROBE_ART=<file of names>` for
`gather_content.py`: each listed image is published as its own colour.

Pieces the client stretches or turns (title bar, buttons, slider, account icons,
loading ball) are drawn at screen size by `tools/draw_ui.py` (needs Pillow),
after screenshots of the original. Put the same names in a probe list to move or
add one.

On Waydroid, `pm clear` on 12.4.02 leaves it asking for a storage permission it
does not declare; reinstalling (`FM19_GAME=12 tools/run.sh 60 --install`) cures it.

## Menu music

Put your own looping track at `music/menu.mp3` (not distributed). The game's
music lives in audio banks that are lost, so a small Java helper
(`tools/java/`, needs a JDK) plays this file instead, from the moment the server
creates the player's session until the game is closed, and only while the game is
on screen. `build_apk.py` includes it in 13.0.03; add it to a 12.4.02 APK with
`tools/patch_apk12.py`. Version 12 served with the original content (below)
plays the real music, so the server leaves the helper silent there.

## Original content (12.4.02)

EA's server still holds the October 2018 beta content of FIFA Mobile 19. Its
list is `http://eaassets-a.akamaihd.net/fifa/u/f/fm19/beta/d/Qwl5mV2BZD?platform=Android`,
an encrypted database. Decrypt it to `work/cdn2018/fm19.sqlite` with
`tools/decrypt_db.py` (needs `unicorn` and `pyelftools`), then fetch what it
lists with `tools/mirror_cdn.py work/cdn2018/fm19.sqlite <base URL>`.
`gather_content.py --game 12` then publishes those files, and the server builds
the squad from the original player database. None of it is distributed here.

The main menu opens with this content. The profile (`server/users.py`, kept in
`server/users.db`) holds the manager's name; currencies, store, season and most
other replies are still empty, and `tools/patch_apk12.py` patches the engine
around them, so the top bar shows no balances.

`content/<version>/component_TAPTOPLAY` is the login screen's button, a layout in the
client's own XML: `<element bind-type=...>` nodes, `${...}` expressions and
`<eval>`. Things learnt writing it:

* An error anywhere makes the whole component vanish without a message.
* Run code that uses elements with `<eval phase="after">`.
* `<anim type="direct">` takes `duration` in milliseconds, `easing` (for
  example `quadIn`) and `end`. It starts from the target's current value, so a
  repeating fade is a `type="script"` animation: `addAnim`, `addDelay`,
  `addAnim`, `loop(-1, null)`.
* `fontFace` is a font file name in the APK's assets. `.ttf` files put in
  `fonts/` (ignored by git) are added by `build_apk.py`. The button asks for
  `Posterama1927W04-SemiBold.ttf`; supply your own licensed copy and rebuild.

Text comes from the language database: the 2019 APK's bootstrap strings, then
`content/strings_EN_US.properties` (our own), then a newer game's bootstrap
strings (`ref27/base.apk`). To see which keys a screen wants, run
`gather_content.py` with `FM19_PROBE_TEXT=<file of candidate keys, one per
line>`; keys with no text then display as themselves.

## Protocol

`POST <base>//g/game/batch`, `Content-Type: application/x.binary`,
protostuff-style protobuf (nested messages are groups). Codec: `server/rpc.py`.

| Message | Fields |
|---|---|
| BatchCollection | 1 Batch (repeated), 2 batch id |
| Batch | 1 path, 2 payload, 3 checksum, 4 retry flag, 5 time or id |
| BatchResponseCollection | 1 BatchResponse (repeated) |
| BatchResponse | 1 status, 2 payload, 3 checksum |

* Request payload: message + 5 random bytes + marker + 5 random bytes. Marker
  `F4`: the client has no obfuscator yet. `19`: it has one (which does nothing
  in our build).
* Reply payload: while the client has no obfuscator, the first one it decodes is
  message + 5 bytes + 4-byte key + 5 bytes. All later payloads are bare. Get this
  wrong and the parser fails on the last field, silently stalling startup.
* Obfuscation is on unless forced off, and with our key its byte multiplier
  loses information, hence the patch.
* Status `200` is sent; the game also did not report an error for `0`.
* Checksum: CRC32 over payload then a secret held in
  `RpcService.BATCH_CHECKSUM_SECRET` (not recovered, hence the patch).
* `system/settings` replies with `kiwi.model._hx_system.SystemSettings`:
  repeated field 1, each `{1: name, 2: value}`. Values live in
  `server/data/settings.json`. Setting names are the constants of
  `madden.enums.ConfigKey` (for example `pf_manifest_url_db`).
* Other route names in the binary include `system/session/create`,
  `system/settings/authenticated`, `content/init`, `content/records`,
  `match/create`, `match/update`, `team/createLineupV2`.

## Nimble

The director reply (`server/responses/director_*.json`) points every service at
`/nimble`. The other `nimble_*.json` files answer the identity calls.

## Finding where startup stalls

    python3 tools/build_apk.py --trace
    tools/run.sh 60 --install
    adb logcat -d -s FM19:I > work/trace.log
    work/venv/bin/python tools/trace_report.py

Each line is one step of a `zinc.flow.Flow`; the last step of the outermost flow
is the one still waiting. `--hook 0x...,0x...` also logs entry into any functions
that begin with `push` (see `tools/hooks.py`).

## Reading the native library

The code is hxcpp output compiled as ARM, with RTTI intact. `tools/elfre.py`
finds class vtables and prints annotated disassembly:

    python3 -m venv work/venv && work/venv/bin/pip install capstone pyelftools
    unzip apk/original.apk lib/armeabi-v7a/libFIFAMobileNeon.so -d work/re
    work/venv/bin/python tools/elfre.py classes 'model\.rpc'
    work/venv/bin/python tools/elfre.py vt com.ea.fifa.model.rpc.BatchResponse
    work/venv/bin/python tools/elfre.py dis 0x23ea38c

## Decompiled engine

    work/venv/bin/python tools/recover_symbols.py   # decomp/symbols.json
    work/venv/bin/python tools/extract_schema.py    # decomp/protocol.proto
    work/venv/bin/python tools/decompile.py --ghidra /path/to/ghidra

Needs Ghidra 12.2 (which needs JDK 25; one unpacked into `work/jdk/` is picked
up) and the library extracted as in the previous section. Everything lands in
`decomp/`, which is derived from EA's code and is never committed.

| Output | Contents |
|---|---|
| `decomp/src/<package>/<Class>.c` | Ghidra's pseudo-C per class, headed by its vtable slot names |
| `decomp/protocol.proto` | every protobuf message the client reads or writes |
| `decomp/symbols.json` | address to name, classes, vtables |

Names come from C++ RTTI and from hxcpp's reflection tables. This is reading
material, not source that compiles back: types are Ghidra's guesses, many
virtual calls show as raw offsets (look them up in the class header), and most
native gameplay code has no names (`--range LO HI` decompiles it anyway). In the
schema, `?` marks a type that was not determined and a bare `message` a nested
type whose class was not determined. Fields inherited or built unusually may be
missing, so check `mergeFrom` when a reply misbehaves.

## Donor data

The 2019 APK ships only bootstrap data (splash, bootstrap strings, fonts, some
images). Everything for matches came from EA's CDN. No dump is known.

A newer FC Mobile build (28.0.01) is a possible donor. Its files are expected in
`ref27/` and are not distributed here.

* Same logical naming. The 2019 binary builds names such as
  `*_fifagen3_ANT_1_GAME_CBAC` and `*_fifagen3_LOCOMOTION_PKG`; the newer cache
  has `dev_fifagen3_ANT_1_GAME_0_CBAC` and similar. 166 of its 1941 resource
  names appear literally in the 2019 binary.
* Animation bundles: `tools/check_ant_compat.py` unpacks 12 bundles from the
  newer `base.apk`; of 1838 reflection identifiers only 7 are absent from the
  2019 library (primitive type names and parsing noise).

Not verified, any of which could block matches:

* The 2019 engine actually loading any newer file.
* Attribute databases (the newer ones are named `*attribdb_64`; this engine is 32-bit).
* Models, textures, stadiums, shaders, player/team database schemas.
* UI layouts. Most 2019 screens are probably absent from the newer data and
  would need converting or writing.
* The newer main manifest is not plain data.
* Match logic that depended on server responses.

## AI disclosure

Claude Code handles all the heavy work around the engine and server. I take part in testing and making it as close to the original as possible.

## License

GPL-3.0, see `LICENSE`.
