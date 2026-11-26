#!/bin/sh
# Launch a --debuggable build under tools/crashtrace.c until it dies (or for
# $2 seconds) and save each report.  Usage: tools/crashtrace.sh [launches] [seconds]
# ANDROID_SERIAL selects the device; the server must be reachable (adb reverse).
set -u
cd "$(dirname "$0")/.."
pkg=com.openneon.fifamobile
out=work/crash
mkdir -p $out
clang --target=aarch64-linux-android -static -nostdlib -ffreestanding -fno-stack-protector -O1 \
    -fuse-ld=lld -Wl,-e,_start tools/crashtrace.c -o work/crashtrace || exit 1
adb push work/crashtrace /data/local/tmp/crashtrace >/dev/null || exit 1
adb shell "run-as $pkg cp /data/local/tmp/crashtrace . && run-as $pkg chmod 700 crashtrace" || exit 1
adb reverse tcp:8019 tcp:8019 >/dev/null || exit 1
for i in $(seq 1 ${1:-10}); do
    adb shell am force-stop $pkg
    timeout ${2:-20} adb shell "run-as $pkg ./crashtrace $pkg" >$out/$i.txt 2>&1 &
    tracer=$!
    sleep 0.5
    adb shell am start -n $pkg/com.ea.gp.fifamobile.FifaMainActivity >/dev/null
    wait $tracer
    adb shell "run-as $pkg pkill crashtrace" 2>/dev/null
    echo "launch $i: $(grep -c '^signal' $out/$i.txt) signals; $(grep -E '^process' $out/$i.txt || echo 'still running')"
done
adb shell am force-stop $pkg
