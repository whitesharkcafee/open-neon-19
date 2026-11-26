#!/usr/bin/env python3
"""FIFA Mobile 19 private server (discovery stage).

Every request is logged to server/logs/requests.jsonl. The backend call
game/batch is decoded (see rpc.py). Each entry is answered, in this order of
preference, with the bytes of server/responses/<path with / replaced by _>.bin,
a generated message (HANDLERS, fed from server/data/), or an empty message. Other
routes are answered from server/responses/<route>.json, or with {}. Response
files are re-read on every request, so they can be edited live.

GET static/<file> serves server/content/<file> (not in git: it holds game data);
a missing file is a 404.
"""
import argparse
import base64
import gzip
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import rpc
import squad
import users

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import make_manifest  # noqa: E402

HERE = Path(__file__).resolve().parent
RESPONSES = HERE / "responses"
LOG = HERE / "logs" / "requests.jsonl"
DATA = HERE / "data"
CONTENT = HERE / "content"
MIRROR = HERE.parent / "work" / "cdn2018" / "files"     # tools/mirror_cdn.py


publishing = threading.Lock()


def game_version(headers) -> int:
    """Major version of the asking client: RPC requests carry "cv=1300003" (13.0.03)
    in their xagent header."""
    found = re.search(r"(?:^|&)cv=(\d+)", headers.get("xagent") or "")
    game = int(found[1]) // 100000 if found else 0
    return game if game in make_manifest.GAMES else max(make_manifest.GAMES)


def settings(game: int) -> bytes:
    return rpc.system_settings(make_manifest.settings(game))


def launch_settings(game: int) -> bytes:
    """Asked for once per launch: hand each launch a newly published manifest."""
    with publishing:
        make_manifest.republish(game)
        return settings(game)


# Versions whose player has got as far as the menu, where the music plays.
in_menu = set()
MUSIC = HERE.parent / "music" / "menu.mp3"      # your own copy; not distributed


def create_session(game: int) -> bytes:
    # With the original content a 12.4 client plays its own music.
    if not (game == 12 and (squad.MIRROR / "fm19.sqlite").is_file()):
        in_menu.add(game)
    return rpc.session("fm19-session")


def music(route: str, query: dict):
    """For the helper in the APK: whether to play, and the track. A starting game
    says so, which takes it out of the menu again."""
    if route == "music/state":
        game = int(query.get("game", ["0"])[0] or 0)
        if "start" in query:
            in_menu.discard(game)
        return b"1" if game in in_menu else b"0"
    if route == "music/menu.mp3" and MUSIC.is_file():
        return MUSIC.read_bytes()
    return None


def user_roster(game: int) -> bytes:
    # Version 12 only so far, and only with the original data mirrored.
    if game == 12 and (squad.MIRROR / "fm19.sqlite").is_file():
        return squad.roster_lineup()
    return b""


def user_load(game: int) -> bytes:
    return users.load() if game == 12 else b""


def user_tutorial(game: int) -> bytes:
    return users.tutorial() if game == 12 else b""


def unlock_keys(game: int) -> bytes:
    return users.unlock_keys() if game == 12 else b""


HANDLERS = {"unlockkey/getallkeys": unlock_keys, "user/load": user_load, "tutorial/get": user_tutorial, "user/roster": user_roster, "system/settings": settings, "system/settings/authenticated": settings,
            "system/session/create": create_session,
            "telemetry/logNonSessionEvent": lambda game: b""}      # nothing to answer


def route_of(path: str) -> str:
    path = path.split("?", 1)[0].strip("/")
    # Drop the filler segment added by tools/build_apk.py (a prefix of "api/fm19...").
    path = re.sub(r"^(api/fm19(api/?)*|syndir/?)", "", path)
    return re.sub("/+", "/", path).strip("/")


def canned(route: str, suffix: str):
    """Contents of the response file for a route, or None."""
    f = RESPONSES / (route.replace("/", "_") + suffix)
    return f.read_bytes() if route and f.resolve().parent == RESPONSES and f.is_file() else None


def batch_reply(body: bytes, status: int, game: int):
    batch_id, batches = rpc.parse_request(body)
    replies, summary = [], []
    for b in batches:
        payload = canned(b["path"], ".bin")
        route = b["path"].removeprefix("game/")
        if route == "user/name/set":
            payload = users.set_name(b["payload"])
        if swapped := re.fullmatch(r"team/swapLineupSlots/(\d+)/(\d+)/\d+", route):
            if game == 12 and (squad.MIRROR / "fm19.sqlite").is_file():
                payload = squad.swap(int(swapped[1]), int(swapped[2]))
        if payload is None and route in HANDLERS:
            # Batch 0 opens a launch: publish then, and answer any later request
            # for the settings with the same manifest.
            launch = batch_id == 0 and route == "system/settings"
            payload = (launch_settings if launch else HANDLERS[route])(game)
        replies.append((status, payload or b""))
        summary.append({"path": b["path"], "payload_hex": b["payload"].hex(),
                        "obfuscated": b["obfuscated"], "known": payload is not None})
        print(f"  rpc #{batch_id} {b['path']} ({len(b['payload'])} bytes, game {game})", flush=True)
    first_contact = bool(batches) and not batches[0]["obfuscated"]
    return rpc.build_response(replies, first_contact), summary


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        route = route_of(self.path)
        calls, content_type, status = None, "application/json", 200
        if route.startswith("music/"):
            # Asked twice a second, so kept out of the request log.
            data = music(route, parse_qs(urlsplit(self.path).query, keep_blank_values=True))
            self.reply(200 if data is not None else 404, "application/octet-stream", data or b"")
            return
        if route.startswith("static/"):
            root, wanted = CONTENT, route.removeprefix("static/")
            if mirrored := re.fullmatch(r"\d+/cdn/(.+)", wanted):
                root, wanted = MIRROR, mirrored[1]
            f = (root / wanted).resolve()
            known = f.is_relative_to(root.resolve()) and f.is_file()
            reply = f.read_bytes() if known else b""
            status, content_type = 200 if known else 404, "application/octet-stream"
        elif route.endswith("game/batch"):
            reply, calls = batch_reply(body, self.server.status, game_version(self.headers))
            known, content_type = True, "application/x.binary"
        else:
            data = canned(route, ".json")
            # The director names the app it is answering; echo the one that asked.
            asked = parse_qs(urlsplit(self.path).query).get("packageId")
            if data is not None and asked and re.fullmatch(r"[\w.]+", asked[0]):
                data = re.sub(rb'("packageId":\s*")[\w.]+"', rb'\g<1>' + asked[0].encode() + b'"', data)
            known, reply = data is not None, data if data is not None else b"{}"

        entry = {"time": time.time(), "method": self.command, "path": self.path, "route": route,
                 "known": known, "headers": dict(self.headers)}
        if calls is not None:
            entry["calls"] = calls
        try:
            entry["body"] = body.decode()
        except UnicodeDecodeError:
            entry["body_b64"] = base64.b64encode(body).decode()
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps(entry) + "\n")
        print(f"{self.command} {self.path} -> {status} {'known' if known else 'UNKNOWN'}", flush=True)

        self.reply(status, content_type, reply)

    def reply(self, status: int, content_type: str, reply: bytes):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(reply)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(reply)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = handle_any

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1", help="address to bind (default: localhost, used via adb reverse)")
    ap.add_argument("--port", type=int, default=8019)
    ap.add_argument("--status", type=int, default=200, help="status code for RPC replies")
    args = ap.parse_args()
    RESPONSES.mkdir(exist_ok=True)
    print(f"listening on {args.host}:{args.port}", flush=True)
    # The client opens many downloads at once; the default backlog of 5 drops some.
    ThreadingHTTPServer.request_queue_size = 128
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.status = args.status
    server.serve_forever()


if __name__ == "__main__":
    main()
