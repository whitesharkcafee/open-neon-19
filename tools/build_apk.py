#!/usr/bin/env python3
"""Build a FIFA Mobile 19 APK that talks to a private server.

Six edits, then zipalign and sign:
  * libFIFAMobileNeon.so: backend ("fuel") base URL -> private server
  * libFIFAMobileNeon.so: RPC response checksum check always passes
  * libFIFAMobileNeon.so: RPC obfuscation stays off
  * libFIFAMobileNeon.so: downloaded databases are read unencrypted
  * classes.dex: Nimble director URLs (live/int/stage) -> private server
  * network_security_config.xml: allow cleartext HTTP to the server's host
All replacements keep the original byte length.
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

from hooks import branch, patch_hooks

ROOT = Path(__file__).resolve().parent.parent
LIB = "lib/armeabi-v7a/libFIFAMobileNeon.so"
OLD = b"https://fm19.prod.fuel.ddns.ea.com"


def padded_url(base: str) -> bytes:
    url = base.rstrip("/").encode() + b"/"
    room = len(OLD) - len(url)
    if room < 0:
        raise SystemExit(f"server URL is too long ({len(url)} > {len(OLD)} bytes)")
    # Filler path segment; the server strips everything before the API route.
    return url + (b"api/fm19" * 5)[:room]


NSC = "res/xml/network_security_config.xml"
CDN = b"http://cdn.skum.eamobile.com"
DIRECTORS = (b"https://syn-dir.sn.eamobile.com", b"https://director-int.sn.eamobile.com",
             b"https://director-stage.sn.eamobile.com")


# RpcService's response verifier (vaddr == file offset in .text). It compares a
# CRC32 over payload+secret; we do not have the secret.
VERIFY_AT = 0x23EA21C
VERIFY_OLD = bytes.fromhex("30482de908d04de20040a0e1")  # push; sub sp; mov r4, r0
VERIFY_NEW = bytes.fromhex("0100a0e31eff2fe1")          # mov r0, #1; bx lr


def patch_verify(data: bytes) -> bytes:
    if data[VERIFY_AT:VERIFY_AT + len(VERIFY_OLD)] != VERIFY_OLD:
        raise SystemExit("checksum verifier not found at the expected offset")
    return data[:VERIFY_AT] + VERIFY_NEW + data[VERIFY_AT + len(VERIFY_NEW):]


# Both places where RpcService reads "obfuscation_enabled": replace the getBool
# call with "mov r0, #0". Obfuscated requests use a multiplier that loses bits.
OBFUSCATION_CALLS = {0x23E3240: "34ff2fe1", 0x23E51D8: "36ff2fe1"}  # blx r4 / blx r6
MOV_R0_0 = bytes.fromhex("0000a0e3")


def patch_obfuscation(data: bytes) -> bytes:
    for at, old in OBFUSCATION_CALLS.items():
        if data[at:at + 4] != bytes.fromhex(old):
            raise SystemExit(f"obfuscation flag read not found at {at:#x}")
        data = data[:at] + MOV_R0_0 + data[at + 4:]
    return data


# --trace: log every step of every zinc.flow.Flow, and every resource name looked
# up in the manifest, to logcat (tag FM19).
TRACE_LOOKUP = 0x7B98D8         # ManifestManager lookup(this, name)
TRACE_LOOKUP_OLD = "f04f2de9"   # push {r4-r8, sb, sl, fp, lr}
TRACE_SITE = 0x1B28938          # "blx r6" in Flow's step loop
TRACE_SITE_OLD = "36ff2fe1"
TRACE_CAVE = 0x6D40F0           # NearFieldCommunication TX callback (440 bytes)
TRACE_ROOM = 440
TRACE_SYMBOLS = {"CAVE": TRACE_CAVE, "LOG_PRINT": 0x4E90CC,
                 "VT_ASYNC": 0x3C69D64, "VT_SYNC": 0x3C6A4E0, "VT_COND": 0x3C69ECC}


def patch_trace(data: bytes) -> bytes:
    obj, raw = ROOT / "work" / "trace.o", ROOT / "work" / "trace.bin"
    # The resource logger sits after the step tracer; find where before defining its address.
    for lookup_at in (0, None):
        if lookup_at is None:
            symbols = subprocess.run(["llvm-nm", obj], capture_output=True, text=True, check=True).stdout
            offset = next(int(l.split()[0], 16) for l in symbols.splitlines() if l.endswith(" lookup"))
            lookup_at = TRACE_CAVE + offset
        defines = dict(TRACE_SYMBOLS, LOOKUP=lookup_at)
        subprocess.run(["clang", "--target=armv7a-linux-androideabi", "-c", ROOT / "tools" / "trace.s", "-o", obj,
                        *(f"-Wa,-defsym,{k}={v:#x}" for k, v in defines.items())], check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text", obj, raw], check=True)
    code = bytearray(raw.read_bytes())
    relocations = subprocess.run(["llvm-objdump", "-r", obj], capture_output=True, text=True, check=True).stdout
    if len(code) > TRACE_ROOM or "R_ARM" in relocations:
        raise SystemExit("trace code does not fit or still needs relocation")
    for site, old in ((TRACE_SITE, TRACE_SITE_OLD), (TRACE_LOOKUP, TRACE_LOOKUP_OLD)):
        if data[site:site + 4] != bytes.fromhex(old):
            raise SystemExit(f"trace site {site:#x} not found")
    # The logger ends "push; <branch back>" just before its two strings.
    back = code.index(bytes.fromhex(TRACE_LOOKUP_OLD), offset) + 4
    struct.pack_into("<I", code, back, branch(TRACE_CAVE + back, TRACE_LOOKUP + 4))
    out = bytearray(data)
    struct.pack_into("<I", out, TRACE_SITE, branch(TRACE_SITE, TRACE_CAVE, link=True))
    struct.pack_into("<I", out, TRACE_LOOKUP, branch(TRACE_LOOKUP, lookup_at))
    out[TRACE_CAVE:TRACE_CAVE + len(code)] = code
    return bytes(out)


# sqlite3_key: EA encrypts the downloaded databases. We author them ourselves, so
# make the call succeed without installing a key and serve plain SQLite files.
SQLITE_KEY_AT = 0xF2BBAC
SQLITE_KEY_OLD = bytes.fromhex("70402de90040a0e1")  # push {r4-r6, lr}; mov r4, r0
SQLITE_KEY_NEW = bytes.fromhex("0000a0e31eff2fe1")  # mov r0, #0; bx lr


def patch_sqlite_key(data: bytes) -> bytes:
    if data[SQLITE_KEY_AT:SQLITE_KEY_AT + 8] != SQLITE_KEY_OLD:
        raise SystemExit("sqlite3_key not found at the expected offset")
    return data[:SQLITE_KEY_AT] + SQLITE_KEY_NEW + data[SQLITE_KEY_AT + 8:]


# --skip-engine-load (experiment): do not load the match engine's data at startup
# (attribute databases, set plays, cameras, audio...). We have no usable files for
# it, and the loader crashes or hangs on stand-ins.
ENGINE_LOAD_AT = 0x77EC24
ENGINE_LOAD_OLD = bytes.fromhex("f04f2de9")    # push {r4-r8, sb, sl, fp, lr}
BX_LR = bytes.fromhex("1eff2fe1")
# Root._checkBackendStartupAssetsDownloaded: the skipped loader never raises the
# event it waits for, so report the assets as present.
ASSETS_READY_AT = 0x2182944
ASSETS_READY_OLD = bytes.fromhex("1101d0e51eff2fe1")    # ldrb r0, [r0, #0x111]; bx lr
ASSETS_READY_NEW = bytes.fromhex("0100a0e31eff2fe1")    # mov r0, #1; bx lr


def patch_skip_engine_load(data: bytes) -> bytes:
    if data[ENGINE_LOAD_AT:ENGINE_LOAD_AT + 4] != ENGINE_LOAD_OLD:
        raise SystemExit("engine data loader not found at the expected offset")
    if data[ASSETS_READY_AT:ASSETS_READY_AT + 8] != ASSETS_READY_OLD:
        raise SystemExit("startup asset check not found at the expected offset")
    data = data[:ASSETS_READY_AT] + ASSETS_READY_NEW + data[ASSETS_READY_AT + 8:]
    return data[:ENGINE_LOAD_AT] + BX_LR + data[ENGINE_LOAD_AT + 4:]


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
        # const-string vAA, string@BBBB: opcode 0x1a, 16-bit aligned.
        hits = [m.start() for m in re.finditer(rb"\x1a." + re.escape(struct.pack("<H", index)), data, re.S)
                if m.start() % 2 == 0]
        if not hits:
            raise SystemExit(f"no code reference to {director!r}")
        for h in hits:
            struct.pack_into("<H", buf, h + 2, cdn_index)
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
    ap.add_argument("--trace", action="store_true", help="log startup flow steps to logcat (needs clang)")
    ap.add_argument("--hook", default="", help="comma-separated function addresses to log (needs clang)")
    ap.add_argument("--skip-engine-load", action="store_true",
                    help="experiment: start without loading the match engine's data")
    args = ap.parse_args()
    if not args.build_tools:
        raise SystemExit("Android build-tools not found; pass --build-tools")
    if not (ROOT / "apk" / "original.apk").is_file():
        raise SystemExit("put your FIFA Mobile 12.4.02 APK at apk/original.apk")
    (ROOT / "work").mkdir(exist_ok=True)

    new = padded_url(args.server)
    out = ROOT / "work" / "fm19-private.apk"
    unsigned = ROOT / "work" / "unsigned.apk"
    aligned = ROOT / "work" / "aligned.apk"
    keystore = ROOT / "tools" / "debug.keystore"

    with zipfile.ZipFile(ROOT / "apk" / "original.apk") as src, zipfile.ZipFile(unsigned, "w") as dst:
        for info in src.infolist():
            if info.filename.startswith("META-INF/") and info.filename.endswith((".SF", ".DSA", ".RSA", ".MF")):
                continue
            data = src.read(info)
            if info.filename == LIB:
                if data.count(OLD) != 1:
                    raise SystemExit(f"expected one backend URL, found {data.count(OLD)}")
                data = patch_sqlite_key(patch_obfuscation(patch_verify(data.replace(OLD, new))))
                if args.skip_engine_load:
                    data = patch_skip_engine_load(data)
                if args.trace:
                    data = patch_trace(data)
                if args.hook:
                    data = patch_hooks(data, [int(a, 0) for a in args.hook.split(",")], ROOT / "work")
            elif info.filename == "classes.dex":
                data = patch_dex(data, args.server)
            elif info.filename == NSC:
                data = patch_nsc(data, args.server)
            dst.writestr(info, data)
        # Local fonts that our interface files name by file name. Not distributed.
        for font in sorted((ROOT / "fonts").glob("*.ttf")):
            dst.writestr(f"assets/{font.name}", font.read_bytes(), zipfile.ZIP_DEFLATED)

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
    print(f"{out}\nbackend -> {new.decode()}")


if __name__ == "__main__":
    main()
