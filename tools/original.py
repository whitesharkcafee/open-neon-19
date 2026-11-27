"""FM19's original content, mirrored by tools/mirror_cdn.py into work/cdn2018/.

Made for 12.4 and also given to 13.0 (see gather_content.originals). A file counts if it is in the mirror with the listed size.
"""
import re
import sqlite3
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIRROR = ROOT / "work" / "cdn2018"
FILES = MIRROR / "files"
ENCRYPTED = b"DB\x91A\xdb\xc0\xdct"     # how every database starts under the game's key


def entries() -> dict:
    """{resource name: (file id, length, crc)} for the mirrored files."""
    manifest = MIRROR / "fm19.sqlite"
    if not manifest.is_file():
        return {}
    db = sqlite3.connect(f"file:{manifest}?mode=ro", uri=True)
    out = {}
    for name, src, length, crc in db.execute("SELECT name, src, length, crc FROM resources"):
        path = FILES / src
        if src and ".." not in src and path.is_file() and path.stat().st_size == length:
            out[name] = (src, length, crc)
    db.close()
    return out


def older_name(name: str) -> str:
    """The 2019 client's newer format tags, as the 2018 list spells them."""
    return re.sub(r"_V(6|2)$", "_V1", re.sub(r"^v6_", "v1_", name))


def encrypted(src: str) -> bool:
    with (FILES / src).open("rb") as f:
        return f.read(len(ENCRYPTED)) == ENCRYPTED


def decrypted(sources) -> dict:
    """{file id: path of the plain database}, decrypting what is not there yet."""
    out = {src: MIRROR / "plain" / src for src in sources}
    todo = [str(part) for src, plain in out.items() if not plain.is_file() for part in (FILES / src, plain)]
    if todo:
        subprocess.run([ROOT / "work" / "venv" / "bin" / "python", ROOT / "tools" / "decrypt_db.py", *todo],
                       check=True, stdout=subprocess.DEVNULL)
    return out
