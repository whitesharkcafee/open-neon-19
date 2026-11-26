#!/usr/bin/env python3
"""Finish a 12.4.02 APK built by main's build_apk.py.

    tools/patch_apk12.py [apk]              (default work/fm19-private.apk)

* adds the large splash backdrops its layout asks for but the APK lacks
* adds the menu music helper (tools/menu_music.py)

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
