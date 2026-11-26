#!/usr/bin/env python3
"""Build a FIFA Mobile 19 APK that talks to a private server.

Four edits, then zipalign and sign:
  * libFIFAMobileNeon.so: backend ("fuel") base URL -> private server
  * libFIFAMobileNeon.so: RPC response checksum check always passes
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
                data = patch_verify(data.replace(OLD, new))
            elif info.filename == "classes.dex":
                data = patch_dex(data, args.server)
            elif info.filename == NSC:
                data = patch_nsc(data, args.server)
            dst.writestr(info, data)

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
