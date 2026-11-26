# FM19 (12.4.02) private server effort

Goal: make the defunct 2019 Android game launch and be playable against a local
server.

This repository holds only original tooling and notes. It contains no game files:
bring your own APK. Not affiliated with or endorsed by EA or FIFA.

## Status (2026-11-26): server replies are accepted; not playable

| Step | State |
|---|---|
| Original APK runs on Waydroid (x86_64 + libhoudini) | works, stops at "Network required" |
| Nimble director redirected to our server | `{}` is enough to get past it |
| Backend RPC redirected and decoded | works |
| Reply to the first RPC (`game/system/settings`) | accepted (empty payload, status 0) |
| Settings contents | **next**; the loading screen stalls and `madden.main` uses a full core |
| Login, content manifest and downloads | not started |
| Menus, squad, matches | not started |

## Setup

* Put the 12.4.02 APK at `apk/original.apk`.
* Android SDK build-tools (`zipalign`, `apksigner`): set `ANDROID_BUILD_TOOLS`,
  or write the directory into `tools/build-tools.path`.
* A JDK (`keytool`), ADB, and Waydroid with ARM translation.

## Use

    python3 tools/build_apk.py          # work/fm19-private.apk
    tools/run.sh 40 --install           # first time; later just tools/run.sh

* The game reaches the server at `127.0.0.1:8019` through `adb reverse`, which
  works even when a host firewall drops Waydroid-to-host traffic.
* Replacing an original install needs `adb uninstall com.ea.gp.fifamobile` first
  (different signing key).
* The first ADB connection to Waydroid must be allowed in its on-screen dialog.
* `run.sh` keeps a running server; stop it after changing server code. Response
  files are re-read on every request.
* The APK is armeabi-v7a only. 64-bit-only phones cannot run it.

## What the build changes in the APK

| File | Change |
|---|---|
| `libFIFAMobileNeon.so` | backend URL points to the server |
| `libFIFAMobileNeon.so` | RPC response checksum verifier returns true |
| `classes.dex` | Nimble director URLs point to the server |
| `network_security_config.xml` | cleartext HTTP allowed to the server host |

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
  `F4` means plain, `19` obfuscated (obfuscation was off in all captures).
* Checksum: CRC32 over payload then a secret held in
  `RpcService.BATCH_CHECKSUM_SECRET` (not recovered, hence the patch).
* Settings keys read by `RpcService`: `batch_checksum_enabled`,
  `obfuscation_enabled`.
* The settings call is class `madden.service._hx_system.rpc.GetSystemSettings`;
  its reply message class is not yet identified.
* Other route names in the binary include `system/session/create`,
  `system/settings/authenticated`, `content/init`, `content/records`,
  `match/create`, `match/update`, `team/createLineupV2`.
* Manifest-related setting names: `pf_manifest_url_db`, `pf_manifest_url_xml`,
  `pf_static_base_url`.

## Reading the native library

The code is hxcpp output compiled as ARM, with RTTI intact. `tools/elfre.py`
finds class vtables and prints annotated disassembly:

    python3 -m venv work/venv && work/venv/bin/pip install capstone pyelftools
    unzip apk/original.apk lib/armeabi-v7a/libFIFAMobileNeon.so -d work/re
    work/venv/bin/python tools/elfre.py classes 'model\.rpc'
    work/venv/bin/python tools/elfre.py vt com.ea.fifa.model.rpc.BatchResponse
    work/venv/bin/python tools/elfre.py dis 0x23ea38c

## Content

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
