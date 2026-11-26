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
# Top bar widgets that crash without currency definitions load as the plain
# widget they extend: name -> (address, bytes there, where to go instead).
PLAIN_WIDGET, PLAIN_PROFILE = 0x2796C08, 0x27E55D8      # their parents' _afterLoad
REDIRECT = {
    "CoinsWidget": (0x278C808, "f04b2de9", PLAIN_WIDGET),
    "TencentPremiumCurrencyWidget": (0x27E0184, "f04b2de9", PLAIN_WIDGET),
    "StaminaWidget": (0x27D49D8, "f04b2de9", PLAIN_WIDGET),
    "BucksWidget": (0x27890B0, "f0472de9", PLAIN_WIDGET),
    "CurrencyWidget": (0x2790644, "f0412de9", PLAIN_WIDGET),
    "GenericCurrencyWidget": (0x279DE10, "f0482de9", PLAIN_WIDGET),
    "CupsWidget": (0x278F058, "f0472de9", PLAIN_WIDGET),
    "FansWidget": (0x27968A4, "f0472de9", PLAIN_WIDGET),
    "MarketPointWidget": (0x27C3388, "f0412de9", PLAIN_WIDGET),
    "UserProfileWidgetMedium": (0x27E8748, "f0412de9", PLAIN_PROFILE),
}
RETURN_CODE = bytes.fromhex("0000a0e31eff2fe1")      # mov r0, #0; bx lr


def patch_menu(data: bytes) -> bytes:
    out = bytearray(data)
    patches = [(name, at, old, RETURN_CODE) for name, (at, old) in RETURN.items()]
    for name, (at, old, to) in REDIRECT.items():
        branch = 0xEA000000 | ((to - at - 8) >> 2 & 0xFFFFFF)
        patches.append((name, at, old, branch.to_bytes(4, "little")))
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
