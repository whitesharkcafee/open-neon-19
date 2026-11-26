#!/usr/bin/env python3
"""Write server/content/manifest.db and its CRC into server/data/settings.json.

    make_manifest.py [names.txt]

Each line of names.txt is "name" or "name<TAB>source file". A name with a source
file is published with its real length and CRC (the file is copied to
server/content/res/<name>); a bare name is a placeholder, so that a request for
server/content/res/<name> in the log reveals that the game wants it.
"""
import json
import shutil
import sqlite3
import sys
import time
import zlib
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "server"
CONTENT = SERVER / "content"
SETTINGS = SERVER / "data" / "settings.json"


def main():
    rows = []
    (CONTENT / "res").mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 1:
        for line in Path(sys.argv[1]).read_text().splitlines():
            name, _, source = line.partition("\t")
            if not name:
                continue
            length = crc = 1
            if source:
                data = Path(source).read_bytes()
                shutil.copyfile(source, CONTENT / "res" / name)
                length, crc = len(data), zlib.crc32(data)
            rows.append((name, "res/" + name, length, crc))
    db_path = CONTENT / "manifest.tmp"
    db_path.unlink(missing_ok=True)
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE resources (name TEXT PRIMARY KEY, src TEXT NOT NULL, "
               "length INTEGER NOT NULL, crc INTEGER NOT NULL)")
    db.executemany("INSERT INTO resources VALUES (?,?,?,?)", rows)
    # A relaunch with a manifest the client has already cached fails to load it,
    # so make every publication distinct.
    db.execute("CREATE TABLE publication (stamp INTEGER)")
    db.execute("INSERT INTO publication VALUES (?)", (time.time_ns(),))
    db.commit()
    db.close()
    crc = zlib.crc32(db_path.read_bytes())
    # The client recognises a manifest by file name and keeps its cached copy of a
    # name it already has, so every version needs its own.
    for old in CONTENT.glob("manifest*.db"):
        old.unlink()
    db_path = db_path.rename(CONTENT / f"manifest-{crc}.db")
    settings = json.loads(SETTINGS.read_text())
    base = settings["pf_static_base_url"]
    settings["pf_manifest_url_db"] = base + db_path.name
    # The client parses this as a signed 32-bit number.
    settings["manifest_crc"] = str(crc - (1 << 32) if crc >> 31 else crc)
    SETTINGS.write_text(json.dumps(settings, indent=2) + "\n")
    print(f"{db_path}: {len(rows)} resources, crc {crc}")


if __name__ == "__main__":
    main()
