#!/usr/bin/env python3
"""Decode the startup trace of an APK built with --trace.

    adb logcat -d -s FM19:I > work/trace.log
    work/venv/bin/python tools/trace_report.py [work/trace.log]
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elfre import Lib  # noqa: E402

THUNKS = (0x9ABF10, 0x9ABCAC)  # generic bound-method dispatchers
LINE = re.compile(r"flow (\w+) step (\d+) vt (\w+) s (\w+) a (\w+) f (\w+) o (\w+)")


def class_name(lib: Lib, vtable: int) -> str:
    """Qualified hxcpp class name from a vtable's RTTI, else the address."""
    typeinfo = lib.word(vtable - 4)
    name = lib.cstr(lib.word(typeinfo + 4), 300) if typeinfo else None
    if not name:
        return hex(vtable)
    rest, parts = name[1:-1], []
    while rest and rest[0].isdigit():
        n = re.match(r"\d+", rest)[0]
        parts.append(rest[len(n):len(n) + int(n)])
        rest = rest[len(n) + int(n):]
    return ".".join(parts).removesuffix("_obj") or hex(vtable)


def main():
    lib = Lib()
    log = Path(sys.argv[1] if len(sys.argv) > 1 else "work/trace.log")
    for line in log.read_text(errors="replace").splitlines():
        m = LINE.search(line)
        if not m:
            continue
        flow, index = m[1], int(m[2])
        vtable, sync, asynchronous, target, bound = (int(m[i], 16) for i in range(3, 8))
        kind = class_name(lib, vtable).removeprefix("zinc.flow.")
        # A condition returns a value, so its generic thunk can sit in either slot.
        condition = next((e for e in (sync, asynchronous) if e in THUNKS), sync)
        entry = {"AsyncCallStep": asynchronous, "SyncCallStep": sync, "ConditionStep": condition}.get(kind)
        what = ""
        if entry in THUNKS:
            what = f"{class_name(lib, bound)} -> {target:#x}"
        elif entry:
            what = f"closure {entry:#x}"
        if kind == "ConditionStep":
            what += f" (sync {sync:#x} async {asynchronous:#x} target {target:#x})"
        print(line.split()[1], flow, index, kind, what)


if __name__ == "__main__":
    main()
