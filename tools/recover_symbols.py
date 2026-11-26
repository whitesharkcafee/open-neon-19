#!/usr/bin/env python3
"""Recover names from the hxcpp part of libFIFAMobileNeon.so.

Sources, all inside the binary:
  * RTTI typeinfo        -> class names, inheritance and vtables
  * Class_obj::__Field   -> compares a member name, then returns a closure over a
                            small thunk; the thunk calls a vtable slot (method)
                            or a function directly (static method)
  * class registration   -> static lookup functions, next to an exported member
  * .dynsym              -> exported names, used as they are

Writes decomp/symbols.json. Run with work/venv/bin/python.
"""
import json
import multiprocessing
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elfre import Lib  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "decomp" / "symbols.json"
RUNTIME = range(0x800000, 0x9C0000)   # hxcpp runtime and shared hx::Object methods
MEMCMP = 0x4E89AC
LIB = None


def demangle(name: str) -> str:
    """N3com8playfish...Foo_objE -> com.playfish.Foo (empty if not that shape)."""
    if not (name.startswith("N") and name.endswith("E")):
        return ""
    rest, parts = name[1:-1], []
    while rest and rest[0].isdigit():
        n = re.match(r"\d+", rest)[0]
        parts.append(rest[len(n):len(n) + int(n)])
        rest = rest[len(n) + int(n):]
    if rest or not parts or not parts[-1].endswith("_obj"):
        return ""
    parts[-1] = parts[-1][:-4]
    return ".".join(parts)


def find_classes(lib: Lib):
    """{typeinfo address: {name, base, vtable, slots}} for every hxcpp class."""
    classes = {}
    for m in re.finditer(rb"(?<=\0)N(?:\d+[A-Za-z_0-9]+?)+_objE(?=\0)", lib.data):
        name = demangle(m[0].decode())
        address = lib.addr(m.start())
        if not name or address is None:
            continue
        for slot in lib.refs(address):
            typeinfo = slot - 4
            for ref in lib.refs(typeinfo):
                if lib.word(ref - 4) != 0:      # only the primary vtable
                    continue
                slots, p = [], ref + 4
                while True:
                    w = lib.word(p)
                    if not w or not (lib.is_code(w) or p in lib.globals):
                        break
                    slots.append(None if p in lib.globals else w & ~1)
                    p += 4
                if slots:
                    classes[typeinfo] = {"name": name, "base": lib.word(typeinfo + 8),
                                         "vtable": ref + 4, "slots": slots}
    return classes


def find_native(lib: Lib, classes):
    """{address: "Class::vNN"} for C++ classes outside hxcpp, from their RTTI."""
    typeinfos = {}
    for at, symbol in lib.globals.items():          # typeinfo->vptr relocations
        if symbol.startswith("_ZTVN10__cxxabiv"):
            name = lib.word(at + 4)
            text = lib.cstr(name, 600) if name else None
            if text and at not in classes:
                typeinfos[at] = text.lstrip("*")
    if not typeinfos:
        return {}
    mangled = list(typeinfos.values())
    plain = subprocess.run(["c++filt", "-t"], input="\n".join(mangled), capture_output=True,
                           text=True, check=True).stdout.splitlines()
    methods = {}
    for (typeinfo, text), name in zip(typeinfos.items(), plain):
        if name == text or "_obj" in text or name.startswith(("std::", "__cxxabi")):
            continue
        for ref in lib.refs(typeinfo):
            if lib.word(ref - 4) != 0:
                continue
            p = ref + 4
            offset = 0
            while (w := lib.word(p)) and lib.is_code(w):
                methods.setdefault(w & ~1, (name, offset))
                p, offset = p + 4, offset + 4
    return {a: f"{n}::v{o:x}" for a, (n, o) in methods.items()}


def named_thunks(lib: Lib, function: int):
    """Yield (member name, thunk address) pairs from a field lookup function."""
    ins = list(lib.disasm(function, 60000))
    index = {a: i for i, (a, *_) in enumerate(ins)}

    def closure_at(i):
        """First "add r2, pc, ..." from instruction i, before the next name test."""
        for a, mn, ops, note in ins[i:i + 40]:
            if mn == "add" and ops.startswith("r2, pc") and note.startswith("-> "):
                t = int(note.split()[1], 16)
                return t if lib.is_code(t) else None
            if mn == "bl" and ops == f"#{MEMCMP:#x}":
                return None
        return None

    name = None
    for i, (a, mn, ops, note) in enumerate(ins):
        m = re.search(r'"([A-Za-z_]\w*)"', note)
        if m:
            name = m[1]
        elif name and mn == "bl" and ops == f"#{MEMCMP:#x}":
            for j in range(i + 1, min(i + 8, len(ins))):
                _, jmn, jops, _ = ins[j]
                if jmn in ("beq", "bne"):
                    if jmn == "beq":
                        target = index.get(int(jops[1:], 0))
                        thunk = None if target is None else closure_at(target)
                    else:
                        thunk = closure_at(j + 1)
                    if thunk:
                        yield name, thunk
                    break
            name = None


def thunk_target(lib: Lib, thunk: int):
    """("slot", offset) or ("call", address) that a thunk dispatches to."""
    loaded, direct = {}, []
    for _, mn, ops, _ in lib.disasm(thunk, 600):
        m = re.match(r"(\w+), \[\w+, #(0x[0-9a-f]+|\d+)\]$", ops)
        if mn == "ldr" and m:
            loaded[m[1]] = int(m[2], 0)
        elif mn == "blx" and loaded.get(ops, 0) >= 0x9C:
            last = ("slot", loaded[ops])
            direct.append(last)
        elif mn in ("bl", "b") and ops.startswith("#"):
            t = int(ops[1:], 0)
            if lib.is_code(t) and t not in RUNTIME and t >= 0x9C0000 and not thunk <= t < thunk + 600:
                direct.append(("call", t))
    slots = [d for d in direct if d[0] == "slot"]
    if slots:
        return slots[-1]
    return direct[-1] if direct else None


def scan_class(item):
    """Names found in one class's own field lookup functions."""
    typeinfo, slots = item
    found = []
    for f in {s for s in slots if s and s not in RUNTIME}:
        # Only field lookups call memcmp; test cheaply before disassembling.
        start, end = LIB.function(f, 60000)
        if end - start < 80:
            continue
        for name, thunk in named_thunks(LIB, f):
            found.append((f, name, thunk, thunk_target(LIB, thunk)))
    return typeinfo, found


def scan_registration(start):
    """(class name, [code pointers]) if the function registers a class with statics.

    The registered class name is only a hash ("c1945188929"); the real one comes
    from the exported static member the function also touches.
    """
    cls, hashed, pointers, data = None, False, [], []
    for _, mn, ops, note in LIB.disasm(start, 2000):
        if re.fullmatch(r"String 'c\d+'", note):
            hashed = True
        elif mn == "add" and note.startswith("-> "):
            symbol = re.search(r" _ZN((?:\d+\w+?)+?_obj)\d", note)
            if symbol and not cls:
                cls = demangle(f"N{symbol[1]}E") or None
            t = int(note.split()[1], 16)
            if LIB.is_code(t) and t not in RUNTIME:
                pointers.append(t)
            elif LIB.off(t) is None:          # zero-initialised static
                data.append(t)
    return (cls, pointers, data) if hashed and pointers else None


def init():
    global LIB
    LIB = Lib()


def main():
    init()
    classes = find_classes(LIB)
    print(f"{len(classes)} classes", flush=True)
    names = {a: n for a, n in LIB.names.items() if LIB.is_code(a)}

    context = multiprocessing.get_context("fork")
    with context.Pool() as pool:
        results = dict(pool.map(scan_class, [(t, c["slots"]) for t, c in classes.items()], chunksize=8))

        # Slot names are inherited: collect each class's own, then walk up the bases.
        own = {t: {} for t in classes}
        for typeinfo, found in results.items():
            for lookup, name, thunk, target in found:
                if target and target[0] == "slot":
                    own[typeinfo][target[1]] = name
        methods = {}
        for typeinfo, c in classes.items():
            chain, t = [], typeinfo
            while t in classes and t not in chain:
                chain.append(t)
                t = classes[t]["base"]
            slot_names = {}
            for t in reversed(chain):
                slot_names.update(own[t])
            c["slot_names"] = slot_names
            inherited = set(classes[chain[1]]["slots"]) if len(chain) > 1 else set()
            for i, address in enumerate(c["slots"]):
                if not address or address in RUNTIME or address in inherited:
                    continue
                label = slot_names.get(i * 4, f"v{i * 4:x}")
                methods.setdefault(address, f"{c['name']}.{label}")
        names.update(methods)

        lookups = 0
        for typeinfo, found in results.items():
            cls = classes[typeinfo]["name"]
            for lookup, name, thunk, target in found:
                names.setdefault(thunk, f"{cls}.{name}_dyn")
                if lookup not in names or re.search(r"\.v[0-9a-f]+$", names[lookup]):
                    names[lookup] = f"{cls}.__Field_{lookup:x}"
                    lookups += 1

        # Static members, found through the class registration functions.
        print("scanning registrations", flush=True)
        candidates = [s for s in LIB.starts if s >= 0x9C0000 and 40 < LIB.function(s, 5000)[1] - s < 1200]
        registrations = [r for r in pool.map(scan_registration, candidates, chunksize=64) if r]
        statics = 0
        for cls, pointers, _ in registrations:
            for f in pointers if cls else []:
                for name, thunk in named_thunks(LIB, f):
                    target = thunk_target(LIB, thunk)
                    names.setdefault(thunk, f"{cls}.{name}_dyn")
                    if target and target[0] == "call":
                        names[target[1]] = f"{cls}.{name}"
                        statics += 1

    native = find_native(LIB, classes)
    for address, name in native.items():
        names.setdefault(address, name)
    print(f"{len(native)} virtual methods of native C++ classes")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "names": {f"{a:#x}": n for a, n in sorted(names.items())},
        "registrations": [{"pointers": p, "statics": d} for _, p, d in registrations],
        "classes": [{"name": c["name"], "vtable": c["vtable"],
                     "base": classes[c["base"]]["name"] if c["base"] in classes else None,
                     "slots": c["slots"], "slot_names": c["slot_names"]}
                    for c in classes.values()],
    }))
    named_methods = sum(1 for n in methods.values() if not re.search(r"\.v[0-9a-f]+$", n))
    print(f"{len(names)} names: {named_methods} named virtual methods, {len(methods) - named_methods} unnamed, "
          f"{statics} static methods from {len(registrations)} registrations, {lookups} lookup functions")


if __name__ == "__main__":
    main()
