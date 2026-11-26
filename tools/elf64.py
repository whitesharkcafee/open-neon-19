#!/usr/bin/env python3
"""Small helper for reading hxcpp classes in the arm64 libFIFAMobileNeon.so.

    elf64.py vt <Qualified.Class>       vtable entries of Class_obj
    elf64.py dis <address> [max bytes]  annotated disassembly of one function
    elf64.py refs <address|string>      code and data that point at it
    elf64.py classes <regex>            RTTI class names matching regex

Needs capstone and pyelftools (work/venv). Addresses are virtual addresses; in
the first (code and read-only) segment they equal file offsets.
"""
import bisect
import re
import struct
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from elftools.elf.elffile import ELFFile

LIB = Path(__file__).resolve().parent.parent / "work/v13/lib/libFIFAMobileNeon.so"


def sign(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


class Lib:
    def __init__(self, path=LIB):
        self.data = path.read_bytes()
        elf = ELFFile(path.open("rb"))
        self.segments = [(s["p_vaddr"], s["p_filesz"], s["p_offset"])
                         for s in elf.iter_segments() if s["p_type"] == "PT_LOAD"]
        self.sections = {s.name: (s["sh_addr"], s["sh_size"], s["sh_offset"]) for s in elf.iter_sections()}
        dyn = elf.get_section_by_name(".dynsym")
        symbols = [(s.name, s["st_value"]) for s in dyn.iter_symbols()]
        self.names = {v: n for n, v in symbols if v and n}
        # Pointers in data are filled by relocations: slot -> address, or -> symbol name.
        self.pointers = {}
        _, size, off = self.sections[".rela.dyn"]
        for slot, info, addend in struct.iter_unpack("<QQq", self.data[off:off + size]):
            kind, index = info & 0xFFFFFFFF, info >> 32
            if kind == 1027:                                    # R_AARCH64_RELATIVE
                self.pointers[slot] = addend
            elif index and symbols[index][0]:
                self.pointers[slot] = symbols[index][1] + addend if symbols[index][1] else symbols[index][0]
        # PLT: 32-byte header, then 16-byte stubs in .rela.plt order.
        _, size, off = self.sections[".rela.plt"]
        plt = self.sections[".plt"][0] if ".plt" in self.sections else 0
        self.plt = {plt + 32 + 16 * i: symbols[info >> 32][0] for i, (_, info, _) in
                    enumerate(struct.iter_unpack("<QQq", self.data[off:off + size]))}
        # Function starts, from the sorted table in .eh_frame_hdr (pcrel/sdata4 header,
        # datarel/sdata4 entries).
        base, size, off = self.sections[".eh_frame_hdr"]
        count = struct.unpack_from("<I", self.data, off + 8)[0]
        self.starts = [base + struct.unpack_from("<i", self.data, off + 12 + 8 * i)[0] for i in range(count)]
        self._back = self._code = None
        self.md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        self.md.skipdata = True

    def off(self, addr):
        for vaddr, size, offset in self.segments:
            if vaddr <= addr < vaddr + size:
                return offset + addr - vaddr
        return None

    def word(self, addr):
        return struct.unpack_from("<I", self.data, self.off(addr))[0]

    def cstr(self, addr, limit=160):
        o = self.off(addr)
        if o is None:
            return None
        end = self.data.find(b"\0", o, o + limit)
        s = self.data[o:end]
        if end < 0 or len(s) < 2 or not all(32 <= c < 127 or c in (9, 10) for c in s):
            return None
        return s.decode()

    def string_addrs(self, text):
        """Addresses of NUL-terminated copies of text in the first segment."""
        needle = b"\0" + text.encode() + b"\0"
        return [m.start() + 1 for m in re.finditer(re.escape(needle), self.data[:self.segments[0][1]])]

    def function(self, addr):
        i = bisect.bisect_right(self.starts, addr)
        return self.starts[i - 1] if i else None

    def end(self, start):
        i = bisect.bisect_right(self.starts, start)
        text, size, _ = self.sections[".text"]
        return self.starts[i] if i < len(self.starts) else text + size

    def code_refs(self):
        """{target: [instruction]} for every ADRP+ADD / ADRP+LDR / ADR in .text."""
        if self._code is None:
            text, size, off = self.sections[".text"]
            words = memoryview(self.data[off:off + size]).cast("I")
            self._code = {}
            pages = {}                                          # register -> (index, page)
            for i, w in enumerate(words):
                if w & 0x9F000000 == 0x90000000:                # ADRP
                    imm = sign((w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3, 21) << 12
                    pages[w & 31] = (i, ((text + 4 * i) & ~0xFFF) + imm)
                    continue
                if w & 0x9F000000 == 0x10000000:                # ADR
                    imm = sign((w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3, 21)
                    self._code.setdefault(text + 4 * i + imm, []).append(text + 4 * i)
                    continue
                if w & 0xFF800000 == 0x91000000:                # ADD Xd, Xn, #imm{, lsl 12}
                    imm = (w >> 10 & 0xFFF) << (12 if w >> 22 & 1 else 0)
                elif w & 0xBFC00000 == 0xB9400000:              # LDR Wt/Xt, [Xn, #imm]
                    imm = (w >> 10 & 0xFFF) << (2 + (w >> 30 & 1))
                else:
                    continue
                page = pages.get(w >> 5 & 31)
                if page and i - page[0] <= 16:
                    self._code.setdefault(page[1] + imm, []).append(text + 4 * i)
        return self._code

    def data_refs(self, value):
        """Relocated data slots that point at value."""
        if self._back is None:
            self._back = {}
            for slot, target in self.pointers.items():
                self._back.setdefault(target, []).append(slot)
        return self._back.get(value, [])

    @staticmethod
    def mangle(qualified):
        parts = qualified.split(".")
        parts[-1] += "_obj"
        return "N" + "".join(f"{len(p)}{p}" for p in parts) + "E"

    @staticmethod
    def demangle(name):
        parts, s = [], name[1:-1]
        while s and s[0].isdigit():
            n = re.match(r"\d+", s)[0]
            parts.append(s[len(n):len(n) + int(n)])
            s = s[len(n) + int(n):]
        return ".".join(parts).removesuffix("_obj")

    def vtables(self, qualified):
        """(vtable address, offset-to-top, [entry]) for each vtable of a class."""
        for name in self.string_addrs(self.mangle(qualified)):
            for slot in self.data_refs(name):
                typeinfo = slot - 8
                for ref in self.data_refs(typeinfo):
                    top = struct.unpack_from("<q", self.data, self.off(ref - 8))[0]
                    entries, p = [], ref + 8
                    text, size, _ = self.sections[".text"]
                    while True:
                        e = self.pointers.get(p)
                        if e is None or not (isinstance(e, str) or text <= e < text + size or e in self.plt):
                            break
                        entries.append(e)
                        p += 8
                    yield ref + 8, top, entries

    def describe(self, value):
        s = self.cstr(value)
        sym = self.names.get(value)
        target = self.pointers.get(value)
        if target is not None:
            if isinstance(target, str):
                sym = sym or target
            else:
                sym = sym or self.names.get(target)
                if t := self.cstr(target):
                    s = s or f"ptr {t}"
        return f"-> {value:#x}" + (f' "{s}"' if s else "") + (f" {sym}" if sym else "")

    def disasm(self, addr, limit=4000):
        end = min(self.end(addr), addr + limit)
        pages = {}
        for ins in self.md.disasm(self.data[self.off(addr):self.off(addr) + end - addr], addr):
            note, mn, ops = "", ins.mnemonic, ins.op_str
            if m := re.match(r"(x\d+), #(0x[0-9a-f]+|\d+)$", ops):
                if mn == "adrp":
                    pages[m[1]] = int(m[2], 0)
                elif mn == "adr":
                    note = self.describe(int(m[2], 0))
            m = re.match(r"(?:x\d+), (x\d+), #(0x[0-9a-f]+|\d+)$", ops)
            if mn == "add" and m and m[1] in pages:
                note = self.describe(pages[m[1]] + int(m[2], 0))
            m = re.match(r"(?:[wx]\d+), \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]$", ops)
            if mn == "ldr" and m and m[1] in pages:
                note = "[] " + self.describe(pages[m[1]] + int(m[2] or "0", 0))
            if mn in ("bl", "b") and ops.startswith("#"):
                t = int(ops[1:], 0)
                note = self.names.get(t) or self.plt.get(t) or ""
            yield ins.address, mn, ops, note


def main():
    lib = Lib()
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "vt":
        for at, top, entries in lib.vtables(arg):
            print(f"vtable {at:#x} offset-to-top {top}")
            for i, e in enumerate(entries):
                print(f"  +{i * 8:#05x} " + (e if isinstance(e, str) else f"{e:#x} {lib.names.get(e, '')}"))
    elif cmd == "dis":
        for a, mn, ops, note in lib.disasm(int(arg, 0), int(sys.argv[3], 0) if len(sys.argv) > 3 else 4000):
            print(f"{a:#x}  {mn:8} {ops:32} {note}")
    elif cmd == "refs":
        for target in [int(arg, 0)] if arg.startswith("0x") else lib.string_addrs(arg):
            code = lib.code_refs().get(target, [])
            print(f"{target:#x}  code:", [f"{a:#x} in {lib.function(a):#x}" for a in code],
                  " data:", [hex(a) for a in lib.data_refs(target)])
    elif cmd == "classes":
        for m in re.finditer(rb"(?<=\0)N(?:\d+[A-Za-z_0-9]+?)+E(?=\0)", lib.data):
            q = lib.demangle(m[0].decode())
            if re.search(arg, q):
                print(q)


if __name__ == "__main__":
    main()
