#!/usr/bin/env python3
"""Write server/content/<game>/manifest-<crc>.db and the settings that name it.

    make_manifest.py <game> [names.txt]        game: 12 (12.4.02) or 13 (13.0.03)

Each line of names.txt is "name" or "name<TAB>source file". A name with a source
file is published with its real length and CRC (the file is copied to
server/content/<game>/res/<name>, and listed as res/v<crc>/<name>: the client
fetches a file again only when its address changes); a bare name is a placeholder, so that a request for
server/content/<game>/res/<name> in the log reveals that the game wants it.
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
SETTINGS = SERVER / "data" / "settings.json"          # shared by all versions
GAMES = (12, 13)                                      # major client versions served


def settings(game: int) -> dict:
    """The system settings for a game version: the shared ones plus where its
    current content is (if anything has been published for it)."""
    values = json.loads(SETTINGS.read_text())
    published = CONTENT / str(game) / "published.json"
    if published.is_file():
        values.update(json.loads(published.read_text()))
    return values


def main():
    game = int(sys.argv[1])
    if game not in GAMES:
        raise SystemExit(f"unknown game version {game}")
    folder = CONTENT / str(game)
    rows = []
    (folder / "res").mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 2:
        for line in Path(sys.argv[2]).read_text().splitlines():
            name, _, source = line.partition("\t")
            if not name:
                continue
            if source.startswith("cdn:"):       # mirrored file: "cdn:<id>\tlength\tcrc"
                src, length, crc = source[4:].split("\t")
                rows.append((name, "cdn/" + src, int(length), int(crc)))
                continue
            length = crc = 1
            src = "res/" + name
            if source:
                data = Path(source).read_bytes()
                shutil.copyfile(source, folder / "res" / name)
                length, crc = len(data), zlib.crc32(data)
                src = f"res/v{crc:08x}/{name}"     # the server drops the version
            rows.append((name, src, length, crc))
    db_path = folder / "manifest.tmp"
    db_path.unlink(missing_ok=True)
    db = sqlite3.connect(db_path)
    db.execute("CREATE TABLE resources (name TEXT PRIMARY KEY, src TEXT NOT NULL, "
               "length INTEGER NOT NULL, crc INTEGER NOT NULL)")
    db.executemany("INSERT INTO resources VALUES (?,?,?,?)", rows)
    db.commit()
    db.close()
    crc = publish(game, db_path)
    print(f"game {game}: {len(rows)} resources, crc {crc}")


def publish(game: int, draft: Path) -> int:
    """Make a draft manifest the current one, under a name the client has not seen.

    A relaunch that finds the manifest it cached last time fails with "resource
    download error", so every publication has to be distinct.
    """
    db = sqlite3.connect(draft)
    db.execute("CREATE TABLE IF NOT EXISTS publication (stamp INTEGER)")
    db.execute("DELETE FROM publication")
    db.execute("INSERT INTO publication VALUES (?)", (time.time_ns(),))
    db.commit()
    db.close()
    folder = draft.parent
    crc = zlib.crc32(draft.read_bytes())
    current = draft.rename(folder / f"manifest-{crc}.db")
    base = f"{json.loads(SETTINGS.read_text())['pf_static_base_url']}{game}/"
    (folder / "published.json").write_text(json.dumps({
        "pf_static_base_url": base,
        "pf_manifest_url_db": base + current.name,
        "pf_manifest_url_xml": base + "manifest.xml",
        # The client parses this as a signed 32-bit number.
        "manifest_crc": str(crc - (1 << 32) if crc >> 31 else crc),
        "manifest_paths": base,
    }, indent=2) + "\n")
    # Keep the previous few for a client that is still fetching one.
    for old in sorted(folder.glob("manifest-*.db"), key=lambda p: p.stat().st_mtime_ns)[:-3]:
        old.unlink()
    return crc


def republish(game: int):
    """Publish a game's current content again, if there is any."""
    url = settings(game).get("pf_manifest_url_db", "")
    current = CONTENT / str(game) / url.rsplit("/", 1)[-1]
    if current.is_file():
        draft = current.parent / "manifest.tmp"
        shutil.copyfile(current, draft)
        publish(game, draft)


if __name__ == "__main__":
    main()
