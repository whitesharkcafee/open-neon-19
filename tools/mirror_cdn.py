#!/usr/bin/env python3
"""Keep a local copy of the content an original manifest lists.

    tools/mirror_cdn.py <manifest.sqlite> <base URL> [folder]

The manifest is a decrypted FM19 content list (table resources: name, src,
length, crc); each file is fetched from <base URL>/<src>?platform=Android and
kept as <folder>/<src> (default work/cdn2018/files) only if its length and CRC
match. Run it again to resume or to retry failures, which are listed in
<folder>/../failed.txt. The files are EA's: never commit them.
"""
import concurrent.futures
import http.client
import shutil
import sqlite3
import sys
import threading
import time
import zlib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
WORKERS = 12                # persistent connections; enough without hammering the server
ATTEMPTS = 6


def matches(data: bytes, length: int, crc: int) -> bool:
    return len(data) == length and zlib.crc32(data) == crc & 0xFFFFFFFF


local = threading.local()


def download(url: str):
    """(status, body). Each thread keeps its connection: the server throttles
    clients that open a new one for every file."""
    parts = urlsplit(url)
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    try:
        if getattr(local, "connection", None) is None:
            local.connection = kind(parts.netloc, timeout=15)
        local.connection.request("GET", f"{parts.path}?{parts.query}", headers={"User-Agent": "curl/8"})
        reply = local.connection.getresponse()
        return reply.status, reply.read()
    except (OSError, http.client.HTTPException):
        local.connection.close()
        local.connection = None
        raise


def fetch(base: str, folder: Path, src: str, length: int, crc: int):
    """Returns (src, None) once the file is in the folder, else (src, reason)."""
    target = folder / src
    if target.is_file() and target.stat().st_size == length and matches(target.read_bytes(), length, crc):
        return src, None
    reason = ""
    for attempt in range(ATTEMPTS):
        try:
            status, data = download(f"{base}/{src}?platform=Android")
            if status == 200 and matches(data, length, crc):
                target.parent.mkdir(parents=True, exist_ok=True)
                part = target.with_name(target.name + ".part")
                part.write_bytes(data)
                part.replace(target)
                return src, None
            if status != 200:
                reason = f"HTTP {status}"
                if status in (403, 404, 410):
                    break
            else:
                reason = f"wrong content ({len(data)} bytes, expected {length})"
        except (OSError, http.client.HTTPException) as error:
            reason = str(error) or type(error).__name__
        time.sleep(min(2 ** attempt, 4))
    return src, reason


def main():
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    manifest, base = sys.argv[1], sys.argv[2].rstrip("/")
    folder = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "work" / "cdn2018" / "files"
    db = sqlite3.connect(f"file:{manifest}?mode=ro", uri=True)
    wanted, names, skipped = {}, {}, []
    for name, src, length, crc in db.execute("SELECT name, src, length, crc FROM resources"):
        # Paths come from a downloaded file: keep them inside the folder.
        if not src or src.startswith("/") or ".." in src.split("/"):
            if src or length:
                skipped.append(f"{name}\t{src}\tunusable path")
            continue
        if wanted.setdefault(src, (length, crc)) != (length, crc):
            skipped.append(f"{name}\t{src}\tlisted twice with different content")
        names.setdefault(src, name)
    total = sum(length for length, _ in wanted.values())
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < total * 1.2:
        raise SystemExit(f"not enough free space for {total / 1e9:.2f} GB")
    print(f"{len(wanted)} files, {total / 1e9:.2f} GB", flush=True)

    done = got = 0
    failed, missing_in_a_row, started = [], 0, time.time()
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        jobs = [pool.submit(fetch, base, folder, src, *info) for src, info in wanted.items()]
        for job in concurrent.futures.as_completed(jobs):
            src, reason = job.result()
            done += 1
            if reason:
                failed.append(f"{names[src]}\t{src}\t{reason}")
                missing_in_a_row += 1
            else:
                got += wanted[src][0]
                missing_in_a_row = 0
            if missing_in_a_row >= 200:                 # the server is refusing us: stop asking
                pool.shutdown(cancel_futures=True)
                print("stopped: 200 failures in a row", flush=True)
                break
            if done % 2000 == 0:
                print(f"{done}/{len(wanted)}  {got / 1e9:.2f} GB  {len(failed)} failed  "
                      f"{time.time() - started:.0f} s", flush=True)
    (folder.parent / "failed.txt").write_text("".join(line + "\n" for line in skipped + sorted(failed)))
    print(f"finished: {done - len(failed)} of {len(wanted)} files ({got / 1e9:.2f} GB), "
          f"{len(failed)} failed, {len(skipped)} entries skipped", flush=True)


if __name__ == "__main__":
    main()
