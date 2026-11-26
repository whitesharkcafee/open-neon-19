#!/usr/bin/env python3
"""Give a 12.4.02 APK the large splash backdrops its layout asks for.

    tools/add_backdrops.py [apk]            (default work/fm19-private.apk)

splash19_v2.xml sends high-resolution screens to two images that the APK does
not contain, leaving the loading screen black until the content download has
brought them. Each is added as a copy of the smaller one, then the APK is
aligned and signed again with the project key.
"""
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLED = "assets/Data/DynamicAssets/android/"


def main():
    apk = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "work" / "fm19-private.apk"
    tools = Path((ROOT / "tools" / "build-tools.path").read_text().strip())
    unsigned, aligned = apk.with_suffix(".unsigned.apk"), apk.with_suffix(".aligned.apk")
    with zipfile.ZipFile(apk) as src:
        present = set(src.namelist())
        layout = src.read(BUNDLED + "splash19_v2.xml").decode()
        ids = dict(re.findall(r'<resource name="([^"]+)" value="([^"]+)"', layout))
        added = {}
        for name, ident in ids.items():
            small = ids.get(name.removesuffix("2048") + "1024")
            if name.endswith("_2048") and BUNDLED + ident not in present and small and BUNDLED + small in present:
                added[BUNDLED + ident] = (src.read(BUNDLED + small), src.getinfo(BUNDLED + small).compress_type)
        if not added:
            print(f"{apk.name}: nothing to add")
            return
        with zipfile.ZipFile(unsigned, "w") as dst:
            for info in src.infolist():
                if not info.filename.startswith("META-INF/"):
                    dst.writestr(info, src.read(info))
            for name, (data, compression) in added.items():
                dst.writestr(name, data, compression)
    subprocess.run([tools / "zipalign", "-f", "-p", "4", unsigned, aligned], check=True)
    subprocess.run([tools / "apksigner", "sign", "--ks", ROOT / "tools" / "debug.keystore",
                    "--ks-pass", "pass:android", "--out", apk, aligned], check=True)
    unsigned.unlink()
    aligned.unlink()
    print(f"{apk.name}: added {len(added)} backdrops")


if __name__ == "__main__":
    main()
