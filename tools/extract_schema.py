#!/usr/bin/env python3
"""Recover the protobuf messages the client reads and writes.

For every generated message class (mergeFrom + writeTo):
  field number  from set_<name>, which calls setFieldInitialised(number); lists
                have no setter, so their number comes from writeTo
  field type    from mergeFrom: which CodedInputStream method feeds which member
  repeated      member accessed through its getter and filled in a loop
  message type  the message class constructed next to readObject

Reads decomp/symbols.json (recover_symbols.py); writes decomp/protocol.proto
and protocol.json.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elfre import Lib  # noqa: E402
from recover_symbols import MEMCMP, demangle  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent / "decomp"
STREAM = "com.google.protobuf.Coded{}putStream"
TYPES = {"Int32": "int32", "Int64": "int64", "UInt32": "uint32", "UInt64": "uint64", "SInt32": "sint32",
         "SInt64": "sint64", "Fixed32": "fixed32", "Fixed64": "fixed64", "SFixed32": "sfixed32",
         "SFixed64": "sfixed64", "Double": "double", "Float": "float", "Bool": "bool", "String": "string",
         "Bytes": "bytes", "Enum": "enum", "Object": "message"}


def events(lib, function, roles):
    """Walk a method, following which registers hold the object or the stream.

    roles: initial register -> tag. Yields ("load", object tag, vtable offset),
    ("num", value) for "mov r1, #n", ("vtable", address) for class pointers,
    ("call", address) for direct calls, ("mclass", class name) for loads of a
    class object and ("end",) at unconditional branches. Each is preceded by the
    instruction address: yields (address, event).
    """
    regs = dict(roles)
    for address, mn, ops, note in lib.disasm(function, 12000):
        symbol = re.search(r"_ZN((?:\d+\w+?)+?_obj)8__mClassE", note)
        if symbol and mn == "ldr":
            yield address, ("mclass", demangle(f"N{symbol[1]}E"))
        parts = ops.split(", ")
        if mn == "mov" and len(parts) == 2:
            if parts[1].startswith("#"):
                if parts[0] == "r1":
                    yield address, ("num", int(parts[1][1:], 0))
                regs.pop(parts[0], None)
            elif parts[1] in regs:
                regs[parts[0]] = regs[parts[1]]
            else:
                regs.pop(parts[0], None)
            continue
        m = re.match(r"(\w+), \[(\w+)(?:, #(0x[0-9a-f]+|\d+))?\]$", ops)
        if mn == "ldr" and m:
            dst, src, off = m[1], m[2], int(m[3] or "0", 0)
            tag = regs.get(src)
            regs.pop(dst, None)
            if tag == "pstream" and off == 0:
                regs[dst] = "stream"
            elif tag in ("self", "stream") and off == 0:
                regs[dst] = "vt_" + tag
            elif tag == "self" and 0 < off < 0x9C:
                yield address, ("member", off)
            elif tag in ("vt_self", "vt_stream") and off >= 0x9C:
                yield address, ("load", tag[3:], off)
            continue
        if mn == "ldr" and note.startswith("[] -> "):
            yield address, ("vtable", int(note.split()[2], 16))
        if mn == "add" and note.startswith("-> "):
            yield address, ("vtable", int(note.split()[1], 16))
        elif mn == "bl" and ops.startswith("#"):
            yield address, ("call", int(ops[1:], 0))
            for r in ("r0", "r1", "r2", "r3"):
                regs.pop(r, None)
            continue
        elif mn == "blx":
            for r in ("r0", "r1", "r2", "r3"):
                regs.pop(r, None)
        elif mn in ("b", "bx") or (mn == "pop" and "pc" in ops):
            yield address, ("end",)
        if parts and not mn.startswith(("str", "cmp", "tst", "b", "push")):
            regs.pop(parts[0], None)


def switch_cases(lib, function):
    """{field number: block address} from the dispatch on the tag in mergeFrom."""
    ins = list(lib.disasm(function, 12000))
    cases = {}
    for i, (address, mn, ops, _) in enumerate(ins):
        if mn == "add" and re.match(r"pc, r\d+, r\d+$", ops):     # jump table
            bound = next((o for _, m, o, _ in reversed(ins[max(0, i - 8):i]) if m == "cmp"), None)
            table = next((a + 8 + int(o.split("#")[1], 0) for a, m, o, _ in ins[max(0, i - 6):i]
                          if m == "add" and re.match(r"r\d+, pc, #", o)), None)
            if bound and table and "#" in bound:
                for n in range(int(bound.split("#")[1], 0) + 1):
                    cases[n] = (table + lib.word(table + 4 * n)) & 0xFFFFFFFF
            return {n: t for n, t in cases.items() if n}
        m = re.match(r"r0, #(0x[0-9a-f]+|\d+)$", ops)
        if mn == "cmp" and m and i + 1 < len(ins) and int(m[1], 0):
            _, branch, target, _ = ins[i + 1]
            if branch == "beq":
                cases.setdefault(int(m[1], 0), int(target[1:], 0))
            elif branch == "bne" and i + 2 < len(ins):
                cases.setdefault(int(m[1], 0), ins[i + 2][0])
    return cases


def member_offsets(lib, c):
    """{object offset: field name} for plain members, from the field lookups."""
    out = {}
    for function in {f for f in c["slots"] if f and f >= 0x9C0000}:
        ins = list(lib.disasm(function, 20000))
        index = {a: i for i, (a, *_) in enumerate(ins)}
        name = None
        for i, (_, mn, ops, note) in enumerate(ins):
            quoted = re.search(r'"(\w+)"', note)
            if quoted:
                name = quoted[1]
            elif name and mn == "bl" and ops == f"#{MEMCMP:#x}":
                for j in range(i + 1, min(i + 8, len(ins))):
                    if ins[j][1] in ("beq", "bne"):
                        k = index.get(int(ins[j][2][1:], 0)) if ins[j][1] == "beq" else j + 1
                        for _, m2, o2, _ in ins[k:k + 6] if k is not None else []:
                            hit = re.match(r"r\d+, \[r\d+, #(0x[0-9a-f]+|\d+)\]$", o2)
                            if m2 == "ldr" and hit and int(hit[1], 0) < 0x9C:
                                if name not in c["method"] and not name.startswith(("get_", "set_")):
                                    out.setdefault(int(hit[1], 0), name)
                                break
                        break
                name = None
    return out


def main():
    lib = Lib()
    data = json.loads((ROOT / "symbols.json").read_text())
    classes = {}
    for c in data["classes"]:
        c["by_offset"] = {int(k): v for k, v in c["slot_names"].items()}
        c["method"] = {v: c["slots"][o // 4] for o, v in c["by_offset"].items() if o // 4 < len(c["slots"])}
        classes[c["name"]] = c
    stream_in = classes[STREAM.format("In")]["by_offset"]
    stream_out = classes[STREAM.format("Out")]["by_offset"]
    messages = {n: c for n, c in classes.items() if {"mergeFrom", "writeTo"} <= set(c["method"])
                and not n.startswith("com.google")}
    # A class reference is either its vtable (allocation) or its typeinfo (checked casts).
    vtables = {c["vtable"]: n for n, c in messages.items()}
    vtables.update({lib.word(c["vtable"] - 4): n for n, c in messages.items()})
    constructed = {}

    def builds(function):
        """Message class constructed by a function (its allocator), if any."""
        if function not in constructed:
            constructed[function] = None
            start, end = lib.function(function, 600)
            if function >= 0x9C0000 and end - start < 600:
                for _, mn, _, note in lib.disasm(function, 600):
                    if mn == "add" and note.startswith("-> "):
                        v = int(note.split()[1], 16)
                        found = vtables.get(v) or vtables.get(v + 8)
                        if found:
                            constructed[function] = found
                            break
        return constructed[function]

    # Class objects passed to readObject are statics filled in by each class's
    # registration function, which also holds a pointer to its allocator.
    class_objects = {}
    for r in data["registrations"]:
        found = next((m for p in r["pointers"] if (m := builds(p))), None)
        for static in r["statics"] if found else []:
            class_objects.setdefault(static, found)

    result = {}
    for name, c in sorted(messages.items()):
        fields = {}

        def field(member):
            return fields.setdefault(member, {})

        initialised = next((o for o, v in c["by_offset"].items() if v == "setFieldInitialised"), None)
        for member, address in c["method"].items():
            if member.startswith("set_") and address:
                # Setters returning an object take "this" in r1, the others in r0.
                for register in ("r0", "r1"):
                    seen = [e for _, e in events(lib, address, {register: "self"})]
                    numbers = [e[1] for e in seen if e[0] == "num"]
                    if ("load", "self", initialised) in seen and len(numbers) == 1:
                        field(member[4:])["number"] = numbers[0]
                        break

        plain = member_offsets(lib, c)

        def member_of(offset):
            label = c["by_offset"].get(offset, "")
            return (label[4:], label[:3]) if label[:4] in ("set_", "get_") else (None, None)

        # mergeFrom(this, stream&): each case of the tag switch handles one field.
        merge = c["method"]["mergeFrom"]
        seen = list(events(lib, merge, {"r0": "self", "r1": "pstream"}))
        cases = switch_cases(lib, merge)
        starts = sorted(set(cases.values()))
        for number, start in cases.items():
            limit = next((t for t in starts if t > start), start + 0x400)
            read = member = nested = None
            repeated = False
            for address, e in seen:
                if not start <= address < limit:
                    continue
                if e[0] == "load" and e[1] == "stream":
                    label = stream_in.get(e[2], "")
                    if label == "readTag":
                        break
                    if label.startswith("read") and label[4:] in TYPES and not read:
                        read = TYPES[label[4:]]
                elif e[0] == "load":
                    m, kind = member_of(e[2])
                    if m and not member:
                        member = m
                elif e[0] == "member":
                    member = member or plain.get(e[1])
                elif e[0] == "call":
                    nested = nested or builds(e[1])
                elif e[0] == "vtable":
                    nested = (nested or vtables.get(e[1]) or vtables.get(e[1] + 8)
                              or class_objects.get(e[1]))
                elif e[0] == "mclass" and e[1] in messages:
                    nested = nested or e[1]
                elif e[0] == "end" and read and member:
                    break
            if not member:
                # Nested objects are often assigned after the loop: attach the
                # type to the member that setters already tied to this number.
                member = next((m for m, f in fields.items()
                               if f.get("number") == number and "type" not in f), None)
            if not (read and member):
                continue
            repeated = member.endswith("List") or member.endswith("Collection")
            f = field(member)
            f.setdefault("number", number)
            f.setdefault("type", read)
            if repeated:
                f["repeated"] = True
            if read == "message" and nested:
                f["message"] = nested

        result[name] = fields

    (ROOT / "protocol.json").write_text(json.dumps(result, indent=1))
    lines = ['// Recovered from the client. "?" marks what the analysis could not determine.', ""]
    complete = total = 0
    for name, fields in result.items():
        lines.append(f"message {name.replace('.', '_')} {{")
        for member, f in sorted(fields.items(), key=lambda kv: (kv[1].get("number", 999), kv[0])):
            kind = f.get("message", "").replace(".", "_") or f.get("type", "?")
            label = "repeated " if f.get("repeated") else ""
            lines.append(f"  {label}{kind} {member} = {f.get('number', '?')};")
            total += 1
            complete += "number" in f and "type" in f
        lines += ["}", ""]
    (ROOT / "protocol.proto").write_text("\n".join(lines))
    print(f"{len(result)} messages, {total} fields, {complete} with both number and type")


if __name__ == "__main__":
    main()
