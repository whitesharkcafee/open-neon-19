"""The 2019 look on the newer game: its images under the names the newer loading
screen asks for. Only images change. 19's own layout (splash19_v2.xml) leaves out
elements that 13.0's loading code uses, and gives a black screen."""
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APK = ROOT / "apk" / "13" / "original.apk"
APK_19 = ROOT / "apk" / "original.apk"          # optional: source of the 2019 art
BUNDLED = "assets/Data/DynamicAssets/android/"


def resources(apk: zipfile.ZipFile, layout: str):
    """{resource name: bundled file id} listed by a splash layout."""
    out = {}
    for tag in re.findall(r"<resource [^>]*/>", apk.read(BUNDLED + layout).decode()):
        attributes = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        out[attributes["name"]] = attributes["value"]
    return out


def images():
    """{13.0 resource name: (13.0 bundled file id, 2019 image)}."""
    if not APK_19.is_file():
        return {}
    with zipfile.ZipFile(APK) as new, zipfile.ZipFile(APK_19) as old:
        art = {name.replace("_V2_", "_"): old.read(BUNDLED + ident)
               for name, ident in resources(old, "splash19_v2.xml").items() if BUNDLED + ident in old.namelist()}
        out = {}
        for name, ident in resources(new, "splash20.xml").items():
            # Only the smaller of each backdrop pair ships.
            data = art.get(name) or art.get(re.sub("_2048$", "_1024", name))
            if data:
                out[name] = (ident, data)
    return out


def icons():
    """{path in the 13.0 APK: 2019 data} for the launcher icon (plain, round and
    the adaptive layers). Both APKs keep them under the same resource names."""
    if not APK_19.is_file():
        return {}
    with zipfile.ZipFile(APK) as new, zipfile.ZipFile(APK_19) as old:
        names = [n for n in new.namelist() if re.fullmatch(r"res/mipmap-[\w-]+/ic_launcher\w*\.png", n)]
        missing = set(names) - set(old.namelist())
        if not names or missing:
            raise SystemExit(f"launcher icons do not line up between the APKs: {sorted(missing)}")
        return {n: old.read(n) for n in names}
