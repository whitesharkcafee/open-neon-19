# Installing the FM19 private server

This guide assumes you already have the game files ("assets"). The repository
ships none of them, so you have to supply your own. It follows what is on GitHub
(`whitesharkcafee/open-neon-19`): the work is on the **`64bit-mimic`** branch,
which builds FIFA Mobile 13.0.03 (arm64) so that it looks like 19 and installs
it as `com.openneon.fifamobile`. The `main` branch holds only the early 12.4.02
work, which stops at the login screen.

```sh
git clone https://github.com/whitesharkcafee/open-neon-19.git
cd open-neon-19
git checkout 64bit-mimic
```

Run every command below from this folder.

## 1. What you need

Software on the PC (Linux):

| Tool | Used for |
|---|---|
| Python 3.11+ with Pillow (`pip install pillow`) | server, build, content |
| Android SDK: build-tools (`zipalign`, `apksigner`, `d8`) **and** a platform (`platforms/android-*/android.jar`) | signing the APK, building the music helper |
| A JDK (`javac`, `keytool`) | music helper, signing key |
| ADB | installing, and `adb reverse` to the server |
| Optional: `unicorn`, `pyelftools` | decrypting the original 2018 content list |
| Optional: `clang`, LLVM binutils | only `--trace` and `--crash-log` builds |

Tell the build where the build-tools are: set `ANDROID_BUILD_TOOLS`,
`ANDROID_HOME` or `ANDROID_SDK_ROOT`, or write the directory into
`tools/build-tools.path`. The platform folder has to sit beside it
(`<sdk>/platforms/android-NN/android.jar`).

A device: an arm64 Android phone (tested on Android 16). Waydroid also runs the
build, but its screen stays black, so use a phone for anything you want to see.

## 2. Put the assets in place

All of these paths are git-ignored. Never commit them.

| Asset | Where | Needed? |
|---|---|---|
| FIFA Mobile 13.0.03 APK (arm64, versionCode 30157) | `apk/13/original.apk` | **required** |
| FIFA Mobile 19 12.4.02 APK | `apk/original.apk` | strongly recommended: 19's splash, login art, icon and the interface pictures in `content/art.json` come from it, and the content decryptor reads its key from it |
| Original 2018 content mirror | `work/cdn2018/fm19.sqlite` and `work/cdn2018/files/` | needed for the real menus, players and matches |
| Player card pictures | `work/portraits/` | for card faces |
| Newer FC Mobile donor files | `ref27/base.apk`, `ref27/cache_fcm.tar`, `ref27/split_AssetPack1.apk` | fills names the 2018 content lacks (engine, kits, extra text) |
| Font `Posterama1927W04-SemiBold.ttf` | `fonts/` | the login button's font (your own licensed copy) |
| Menu music | `music/menu.mp3` | optional, any looping track |

If you do not have the content mirror and portraits yet, create them like this
(from the repository root):

```sh
python3 -m venv work/venv
work/venv/bin/pip install pillow unicorn pyelftools capstone

# The original content list (encrypted), then decrypt it with the 12.4.02 APK's key
mkdir -p work/cdn2018
curl -o work/cdn2018/list.enc \
  'http://eaassets-a.akamaihd.net/fifa/u/f/fm19/beta/d/Qwl5mV2BZD?platform=Android'
work/venv/bin/python tools/decrypt_db.py work/cdn2018/list.enc work/cdn2018/fm19.sqlite

# Fetch every file it lists (run again to resume or retry failures)
python3 tools/mirror_cdn.py work/cdn2018/fm19.sqlite http://eaassets-a.akamaihd.net/fifa/u/f/fm19/beta/d

# Card pictures: the starting squad, campaign and store cards, then every Icon
python3 tools/fetch_portraits.py
python3 tools/fetch_portraits.py --icons
```

The files sit in the same directory as the content list, under the names in
its `src` column.

## 3. Publish the content

```sh
python3 tools/gather_content.py --game 13
```

It collects a file for every name the game asks for, in this order: our own
files (`content/`), the APKs, the 2018 mirror, the donor files, then generated
stand-ins. It writes the manifest and the files to `server/content/13/` and
records where each came from in `work/content/origin.json`.

Run it again whenever you change `content/` or the assets. The editor's
"Save & publish" button runs it for you (step 6).

## 4. Build the APK

```sh
python3 tools/build_apk.py
```

The result is `work/fm19-private-64.apk`. The build points the game at
`http://127.0.0.1:8019`, removes the checksum and encryption checks, patches the
crashes, renames the app to `com.openneon.fifamobile` and signs it with
`tools/debug.keystore` (created on first build). Because of the new package name
it installs **beside** an original FIFA Mobile and does not touch it.

Options: `--server URL` for another address, `--skip-engine-load` to leave out
the match engine's data (faster start, no matches), `--trace` to log what the
game asks for (step 8).

## 5. Start the server and install

```sh
python3 server/server.py            # listens on 127.0.0.1:8019
```

Then, with the phone connected over USB or wireless ADB:

```sh
adb install -r -g work/fm19-private-64.apk
adb reverse tcp:8019 tcp:8019       # the phone's 127.0.0.1:8019 -> this PC
```

`adb reverse` lasts until the phone disconnects or restarts: run it again after
reconnecting. Then open the app on the phone. The first launch downloads all
content, so leave it open until the main menu appears.

Players are saved in `server/users.db`. Delete that file to start over.

### Waydroid instead of a phone

`tools/run.sh` does all of step 5 for Waydroid: it starts the session, connects
ADB, starts the server if it is not running, installs and sets up the reverse
port:

```sh
ANDROID_SERIAL=<waydroid ip>:5555 tools/run.sh 60 --install    # first time
tools/run.sh                                                   # later
```

Allow the first ADB connection in Waydroid's on-screen dialog. `run.sh` keeps
the server running, so stop it yourself after changing server code. It also
saves a screenshot to `work/screen.png` and the log to `work/logcat.txt`.

### Without ADB (another device on your network)

Build with the PC's address and start the server on all interfaces:

```sh
python3 tools/build_apk.py --server http://192.168.1.10:8019
python3 server/server.py --host 0.0.0.0
```

Also change `pf_static_base_url` in `server/data/settings.json` to
`http://192.168.1.10:8019/static/`, then run `gather_content.py --game 13`
again so the manifest points to that address. The firewall has to let port
8019 in.

## 6. Change what the server offers

```sh
python3 tools/event_editor.py       # http://127.0.0.1:8020
```

It edits events and their maps, the store, manager levels and news (files in
`content/`). The server follows a saved file at once. Rewards, texts and card
pictures are downloaded by the game, so use "Save & publish" and restart the game.

## 7. When something does not load

* A blank or missing picture or text: build with `--trace`, run the game, then

  ```sh
  adb logcat -d -s FM19:I > work/trace.log
  python3 tools/gather_content.py --game 13 work/trace.log
  ```

  This adds the names it saw to the list and publishes again. Restart the game.
* "Network required" or no requests in `server/logs/requests.jsonl`: the server
  is not running or `adb reverse` was lost.
* Native crashes: build with `--debuggable`, install, run
  `tools/crashtrace.sh 10` and read `work/crash/`. Rebuild without it afterwards.
* Tests that need no game files: `python3 -m unittest discover tests`.
