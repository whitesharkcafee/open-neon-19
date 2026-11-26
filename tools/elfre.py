#!/usr/bin/env python3
"""Small helper for reading hxcpp classes in libFIFAMobileNeon.so (Thumb-2).

    elfre.py vt <Qualified.Class>          vtable entries of Class_obj
    elfre.py dis <address> [max bytes]     annotated disassembly of one function
    elfre.py xref <address|string>         pointers (data) to an address or string
    elfre.py classes <regex>               RTTI class names matching regex

Needs capstone and pyelftools (work/venv).
"""
import bisect
import re
import struct
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB, Cs
from elftools.elf.elffile import ELFFile

LIB = Path(__file__).resolve().parent.parent / "work/re/lib/armeabi-v7a/libFIFAMobileNeon.so"


class Lib:
    STRING_CTOR = 0x99bfa8

    def __init__(self, path=LIB):
        self.data = path.read_bytes()
        elf = ELFFile(path.open("rb"))
        self.sections = [(s["sh_addr"], s["sh_size"], s["sh_offset"], s.name)
                         for s in elf.iter_sections() if s["sh_addr"] and s["sh_type"] != "SHT_NOBITS"]
        dyn = elf.get_section_by_name(".dynsym")
        syms = list(dyn.iter_symbols())
        self.names = {s["st_value"] & ~1: s.name for s in syms if s["st_value"] and s.name}
        # PLT: 20-byte header, then 12-byte ARM stubs in .rel.plt order (16 if a Thumb thunk precedes).
        self.got = {r["r_offset"]: syms[r["r_info_sym"]].name
                    for r in elf.get_section_by_name(".rel.plt").iter_relocations()}
        self.globals = {r["r_offset"]: syms[r["r_info_sym"]].name
                        for r in elf.get_section_by_name(".rel.dyn").iter_relocations() if r["r_info_sym"]}
        ex = elf.get_section_by_name(".ARM.exidx")
        raw, base = ex.data(), ex["sh_addr"]
        starts = []
        for i in range(0, len(raw), 8):
            off = struct.unpack_from("<I", raw, i)[0] & 0x7FFFFFFF
            if off & 0x40000000:
                off -= 0x80000000
            starts.append((base + i + off) & 0xFFFFFFFF)
        self.starts = sorted(set(starts))
        self._words = None
        self.strings = set()                  # (address, length) of string literals seen
        self.arm, self.thumb = Cs(CS_ARCH_ARM, CS_MODE_ARM), Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        self.arm.skipdata = self.thumb.skipdata = True

    def is_arm(self, addr):
        words = [self.word(addr + 4 * i) or 0 for i in range(8)]
        return addr % 4 == 0 and sum(w >> 28 == 0xE for w in words) >= 5

    def off(self, addr):
        for a, size, off, _ in self.sections:
            if a <= addr < a + size:
                return off + addr - a
        return None

    def addr(self, off):
        for a, size, o, _ in self.sections:
            if o <= off < o + size:
                return a + off - o
        return None

    def word(self, addr):
        o = self.off(addr)
        return None if o is None else struct.unpack_from("<I", self.data, o)[0]

    def cstr(self, addr, limit=120):
        o = self.off(addr)
        if o is None:
            return None
        end = self.data.find(b"\0", o, o + limit)
        s = self.data[o:end]
        if end < 0 or len(s) < 2 or not all(32 <= c < 127 or c in (9, 10) for c in s):
            return None
        return s.decode()

    def refs(self, value):
        """Addresses of aligned data words equal to value."""
        if self._words is None:
            self._words = {}
            for a, size, off, name in self.sections:
                if name in (".data.rel.ro", ".data", ".got"):
                    for i in range(0, size & ~3, 4):
                        self._words.setdefault(struct.unpack_from("<I", self.data, off + i)[0], []).append(a + i)
        return self._words.get(value, [])

    def string_addr(self, text):
        i = self.data.find(b"\0" + text.encode() + b"\0")
        return None if i < 0 else self.addr(i + 1)

    @staticmethod
    def mangle(qualified):
        parts = qualified.split(".")
        parts[-1] += "_obj"
        return "N" + "".join(f"{len(p)}{p}" for p in parts) + "E"

    def vtables(self, qualified):
        name = self.string_addr(self.mangle(qualified))
        for slot in self.refs(name) if name else []:
            typeinfo = slot - 4
            for ref in self.refs(typeinfo):
                top = self.word(ref - 4)
                entries, p = [], ref + 4
                while True:
                    w = self.word(p)
                    if w is None or not (w in self.names or self.is_code(w) or p in self.globals):
                        break
                    entries.append(self.globals.get(p) or w & ~1)
                    p += 4
                yield ref + 4, top, entries

    def is_code(self, w):
        return 0x4EA000 <= w < 0x37C7910

    def plt_name(self, target):
        o = self.off(target)
        if o is None:
            return None
        if self.data[o:o + 2] == b"\x78\x47":  # bx pc thunk
            target, o = target + 4, o + 4
        w = struct.unpack_from("<3I", self.data, o)
        if w[0] >> 12 != 0xE28FC or w[2] >> 12 != 0xE5BCF:
            return None

        def imm(x):
            rot, v = (x >> 8 & 15) * 2, x & 255
            return (v >> rot | v << (32 - rot)) & 0xFFFFFFFF

        got = (target + 8 + imm(w[0]) + imm(w[1]) + (w[2] & 0xFFF)) & 0xFFFFFFFF
        return self.got.get(got)

    def function(self, addr, limit=4000):
        i = bisect.bisect_right(self.starts, addr)
        end = self.starts[i] if i < len(self.starts) else addr + limit
        return addr, min(end, addr + limit)

    def disasm(self, addr, limit=4000):
        start, end = self.function(addr, limit)
        code = self.data[self.off(start):self.off(start) + end - start]
        arm = self.is_arm(start)
        regs, pool = {}, set()
        for ins in (self.arm if arm else self.thumb).disasm(code, start):
            if ins.address in pool or ins.address - 2 in pool and not arm:
                continue
            note, ops, mn = "", ins.op_str, ins.mnemonic
            pc = ins.address + 8 if arm else (ins.address + 4) & ~3
            m = re.match(r"(\w+), \[pc(?:, #(-?(?:0x[0-9a-f]+|\d+)))?\]$", ops)
            if mn.startswith("ldr") and m:
                lit = pc + int(m[2] or "0", 0)
                pool.add(lit)
                regs[m[1]] = self.word(lit)
                note = f"={regs[m[1]]:#x}" if regs[m[1]] is not None else ""
            # PC-relative address formation: "add rd, pc" (Thumb) / "add rd, pc, rm" (ARM)
            m = re.match(r"(\w+), pc(?:, (\w+))?$", ops)
            if mn == "add" and m and regs.get(m[2] or m[1]) is not None:
                val = (regs[m[2] or m[1]] + ins.address + (8 if arm else 4)) & 0xFFFFFFFF
                regs[m[1]] = val
                note = self.describe(val)
            m = re.match(r"(\w+), \[(\w+), (\w+)\]!?$", ops)
            if mn.startswith("ldr") and m:
                base = (ins.address + 8) if m[2] == "pc" else regs.get(m[2])
                if base is not None and regs.get(m[3]) is not None:
                    a = (base + regs[m[3]]) & 0xFFFFFFFF
                    note = "[] " + self.describe(a)
                    regs[m[1]] = self.word(a)
            m = re.match(r"(\w+), pc, #(0x[0-9a-f]+|\d+)$", ops)
            if mn == "add" and m:
                regs[m[1]] = pc + int(m[2], 0)
                note = self.describe(regs[m[1]])
            m = re.match(r"(\w+), (\w+), #(0x[0-9a-f]+|\d+)$", ops)
            if mn == "add" and m and regs.get(m[2]) is not None:
                regs[m[1]] = (regs[m[2]] + int(m[3], 0)) & 0xFFFFFFFF
            m = re.match(r"(\w+), #(0x[0-9a-f]+|\d+)$", ops)
            if mn.startswith("mov") and m:
                regs[m[1]] = int(m[2], 0)
            m = re.match(r"(r\d), (r\d)$", ops)
            if mn == "mov" and m:
                regs[m[1]] = regs.get(m[2])
            if mn in ("bl", "blx", "b.w", "b") and ops.startswith("#"):
                t = int(ops[1:], 0)
                note = self.names.get(t) or self.plt_name(t) or note
                if t == self.STRING_CTOR:  # hx::String(char const*, int)
                    p, n = regs.get("r1"), regs.get("r2")
                    o = self.off(p) if p else None
                    if o is not None and n is not None and n < 400:
                        self.strings.add((p, n))
                        note = f"String {self.data[o:o + n].decode('latin1')!r}"
            yield ins.address, mn, ops, note

    def describe(self, val):
        s = self.cstr(val)
        sym = self.globals.get(val) or self.names.get(val)
        if sym is None and (w := self.word(val)):
            sym = self.names.get(w)
            if s is None and (t := self.cstr(w)):
                sym = f'ptr "{t}"'
        return f"-> {val:#x}" + (f' "{s}"' if s else "") + (f" {sym}" if sym else "")


def main():
    lib = Lib()
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "vt":
        for at, top, entries in lib.vtables(arg):
            print(f"vtable {at:#x} offset-to-top {top - (1 << 32) if top >> 31 else top}")
            for i, e in enumerate(entries):
                print(f"  +{i * 4:#05x} " + (e if isinstance(e, str) else f"{e:#x} {lib.names.get(e, '')}"))
    elif cmd == "dis":
        for a, mn, ops, note in lib.disasm(int(arg, 0), int(sys.argv[3], 0) if len(sys.argv) > 3 else 4000):
            print(f"{a:#x}  {mn:8} {ops:32} {note}")
    elif cmd == "xref":
        value = int(arg, 0) if arg.startswith("0x") else lib.string_addr(arg)
        print(hex(value or 0), [hex(r) for r in lib.refs(value)])
    elif cmd == "classes":
        for m in re.finditer(rb"(?<=\0)N(?:\d+[A-Za-z_0-9]+?)+E(?=\0)", lib.data):
            parts, s = [], m[0].decode()[1:-1]
            while s and s[0].isdigit():
                n = re.match(r"\d+", s)[0]
                parts.append(s[len(n):len(n) + int(n)])
                s = s[len(n) + int(n):]
            q = ".".join(parts).removesuffix("_obj")
            if re.search(arg, q):
                print(q)


if __name__ == "__main__":
    main()
