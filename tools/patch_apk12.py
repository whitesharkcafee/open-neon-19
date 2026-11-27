#!/usr/bin/env python3
"""Finish a 12.4.02 APK built by main's build_apk.py.

    tools/patch_apk12.py [apk]              (default work/fm19-private.apk)

* adds the large splash backdrops its layout asks for but the APK lacks
* adds the menu music helper (tools/menu_music.py)
* patches the engine so that the menu opens (see below)

Then aligns and signs it again with the project key. Safe to run twice.
"""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import menu_music

ROOT = Path(__file__).resolve().parent.parent
BUNDLED = "assets/Data/DynamicAssets/android/"
SERVER = "http://127.0.0.1:8019"
ENGINE = "lib/armeabi-v7a/libFIFAMobileNeon.so"
# Workarounds that let the menu open. Each names the function, its address and
# the bytes expected there. All but the first stand in for server data that is
# still missing, and should go when the server sends it.
RETURN = {
    # starts the first match's download through the match engine, which is never
    # started (build_apk.py --skip-engine-load)
    "first match download": (0x780850, "f04f2de9"),
    # never returns while the server sends no match update priority
    "SeasonService._onSettingsChanged": (0x2467E28, "f0482de9"),
    # throws without season data
    "HeadToHeadService._initSubscriptions": (0x22C6B44, "f0412de9"),
    # crashes on an empty store reply
    "CatalogServiceG._onGetStoreDataComplete": (0x2251608, "f04f2de9"),
}
RETURN_CODE = bytes.fromhex("0000a0e31eff2fe1")      # mov r0, #0; bx lr
# Functions handing their result back through r0: answer "none".
NONE = {
    # which pack a top bar "+" offers; crashes while the catalog is empty
    "CatalogServiceG.getRecommendedOutOfCurrencyPackById": (0x224D264, "f04f2de9"),
}
NONE_CODE = bytes.fromhex("0010a0e3001080e51eff2fe1")  # mov r1, #0; str r1, [r0]; bx lr
# A campaign map moves sideways only, as in the released game: where the client works
# out how far it may move up or down (map height minus screen height), subtract the
# height from itself instead. {name: (address, bytes there, bytes to put)}
SIDEWAYS = {
    "campaign map drag, lower": (0x26FE700, "493b7cee", "4c3b7cee"),
    "campaign map drag, height": (0x26FE734, "e22b74ee", "e42b74ee"),
    "campaign map focus": (0x26FEB88, "e00b71ee", "e10b71ee"),
    "campaign map pan, lower": (0x2703414, "4b4b7eee", "4e4b7eee"),
    "campaign map pan, height": (0x2703444, "e22b73ee", "e32b73ee"),
}


def patch_menu(data: bytes) -> bytes:
    out = bytearray(data)
    patches = [(name, at, old, RETURN_CODE) for name, (at, old) in RETURN.items()]
    patches += [(name, at, old, NONE_CODE) for name, (at, old) in NONE.items()]
    patches += [(name, at, old, bytes.fromhex(new)) for name, (at, old, new) in SIDEWAYS.items()]
    for name, at, old, new in patches:
        if out[at:at + len(new)] == new:
            continue                            # done on an earlier run
        if out[at:at + 4] != bytes.fromhex(old):
            raise SystemExit(f"{name} not found at the expected offset")
        out[at:at + len(new)] = new
    return bytes(out)


def main():
    apk = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "work" / "fm19-private.apk"
    tools = Path((ROOT / "tools" / "build-tools.path").read_text().strip())
    unsigned, aligned = apk.with_suffix(".unsigned.apk"), apk.with_suffix(".aligned.apk")
    helper = menu_music.build_dex(tools, SERVER)
    with zipfile.ZipFile(apk) as src:
        present = set(src.namelist())
        layout = src.read(BUNDLED + "splash19_v2.xml").decode()
        ids = dict(re.findall(r'<resource name="([^"]+)" value="([^"]+)"', layout))
        added = {}
        for name, ident in ids.items():
            small = ids.get(name.removesuffix("2048") + "1024")
            if name.endswith("_2048") and BUNDLED + ident not in present and small and BUNDLED + small in present:
                added[BUNDLED + ident] = (src.read(BUNDLED + small), src.getinfo(BUNDLED + small).compress_type)
        manifest = src.read("AndroidManifest.xml")
        hooked = menu_music.CLASS.encode("utf-16le") in manifest or menu_music.CLASS.encode() in manifest
        # The helper's own classes file: replaced if there, else the next free one.
        dex = next((n for n in present if n.endswith(".dex") and b"Lcom/openneon/music/MenuMusic;" in src.read(n)),
                   None) or menu_music.dex_name(present)
        with zipfile.ZipFile(unsigned, "w") as dst:
            for info in src.infolist():
                if info.filename.startswith("META-INF/") or info.filename == dex:
                    continue
                data = src.read(info)
                if info.filename == "AndroidManifest.xml" and not hooked:
                    data = menu_music.hook_manifest(data)
                elif info.filename == ENGINE:
                    data = patch_menu(data)
                dst.writestr(info, data)
            for name, (data, compression) in added.items():
                dst.writestr(name, data, compression)
            dst.writestr(dex, helper, zipfile.ZIP_DEFLATED)
    subprocess.run([tools / "zipalign", "-f", "-p", "4", unsigned, aligned], check=True)
    subprocess.run([tools / "apksigner", "sign", "--ks", ROOT / "tools" / "debug.keystore",
                    "--ks-pass", "pass:android", "--out", apk, aligned], check=True)
    unsigned.unlink()
    aligned.unlink()
    print(f"{apk.name}: menu music in {dex}, {len(added)} backdrops added")


if __name__ == "__main__":
    main()
