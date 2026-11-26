#!/bin/sh
# Start the server (if needed), (re)install the patched game on Waydroid and
# collect a screenshot + logcat.  Usage: tools/run.sh [seconds-to-wait] [--install]
set -u
cd "$(dirname "$0")/.."
mkdir -p work
export ANDROID_SERIAL="${ANDROID_SERIAL:-192.168.240.112:5555}"
wait_s="${1:-40}"
# FM19_GAME=12 runs 12.4.02 (built on main), otherwise 13.0.03 (this branch).
if [ "${FM19_GAME:-13}" = 12 ]; then
    pkg=com.ea.gp.fifamobile apk=work/fm19-private.apk
else
    pkg=com.openneon.fifamobile apk=work/fm19-private-64.apk
fi
activity=com.ea.gp.fifamobile.FifaMainActivity    # classes keep their package

if waydroid status | grep -q STOPPED; then
    setsid waydroid session start >work/waydroid-session.log 2>&1 &
    timeout 90 sh -c 'until waydroid status | grep -qE "IP address:[[:space:]]+[0-9]"; do sleep 3; done'
    setsid waydroid show-full-ui >/dev/null 2>&1 &
    sleep 15
fi
# Waydroid freezes its container while hidden, which makes adb hang.
if waydroid status | grep -q FROZEN; then
    setsid waydroid show-full-ui >/dev/null 2>&1 &
    sleep 5
fi
# After a session restart the old connection stays "offline" until reconnected.
if [ "$(timeout 10 adb get-state 2>/dev/null)" != device ]; then
    timeout 10 adb disconnect "$ANDROID_SERIAL" >/dev/null 2>&1
    timeout 10 adb connect "$ANDROID_SERIAL" >/dev/null
    timeout 30 adb wait-for-device || { echo "adb: $ANDROID_SERIAL not available"; exit 1; }
fi
ss -ltn | grep -q '127.0.0.1:8019 ' || { setsid python3 server/server.py >work/server.log 2>&1 & sleep 1; }

timeout 10 adb shell am force-stop $pkg
if [ "${2:-}" = "--install" ]; then
    timeout 90 adb install --no-incremental -r -g "$apk" || exit 1
fi
timeout 10 adb reverse tcp:8019 tcp:8019 >/dev/null || exit 1
mkdir -p server/logs
: >server/logs/requests.jsonl
timeout 10 adb logcat -c
timeout 20 adb shell am start -W -n $pkg/$activity | grep Status
sleep "$wait_s"
python3 -c 'import json
for l in open("server/logs/requests.jsonl"):
    r = json.loads(l); print(r["method"], r["path"][:150], "(canned)" if r["known"] else "")'
timeout 15 adb shell screencap -p /sdcard/fm19.png 2>/dev/null
timeout 15 adb pull -q /sdcard/fm19.png work/screen.png
timeout 15 adb logcat -d >work/logcat.txt
echo "pid: $(timeout 10 adb shell pidof $pkg)"
