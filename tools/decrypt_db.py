#!/usr/bin/env python3
"""Open FM19's encrypted databases with the game's own codec, run in an emulator.

    work/venv/bin/python tools/decrypt_db.py <encrypted> <plain> [<encrypted> <plain> ...]

The databases are SQLite with page encryption (AES-256, the SQLite Encryption
Extension built into the engine). Both the code and the key are read from your
apk/original.apk at run time. Needs unicorn and pyelftools.
"""
import io, struct, sys, zipfile
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import *
from elftools.elf.elffile import ELFFile
ROOT = Path(__file__).resolve().parent.parent
lib = zipfile.ZipFile(ROOT / "apk/original.apk").read("lib/armeabi-v7a/libFIFAMobileNeon.so")
elf = ELFFile(io.BytesIO(lib))
uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
loads = [s for s in elf.iter_segments() if s.header.p_type == "PT_LOAD"]
top = max(s.header.p_vaddr + s.header.p_memsz for s in loads)
uc.mem_map(0, (top + 0xFFFF) & ~0xFFFF)
for s in loads:
    uc.mem_write(s.header.p_vaddr, s.data())
HEAP, STACK, END = 0x50000000, 0x60000000, 0x70000000
uc.mem_map(HEAP, 0x200000); uc.mem_map(STACK, 0x100000); uc.mem_map(END, 0x1000)
uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
brk = [HEAP + 0x100000]
def alloc(n):
    p = brk[0]; brk[0] += (n + 15) & ~15; return p
def ret(value=None):
    if value is not None: uc.reg_write(UC_ARM_REG_R0, value)
    uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
def hook(uc_, address, size, _):
    r0, r1, r2 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
    if address in (0x4E89B8, 0x4E90FC):      # memcpy
        uc.mem_write(r0, bytes(uc.mem_read(r1, r2))); ret()
    elif address in (0x4E8988, 0x4E8754):    # memclr
        uc.mem_write(r0, bytes(r1)); ret()
    elif address == 0x4E89AC:                # memcmp
        a, b = bytes(uc.mem_read(r0, r2)), bytes(uc.mem_read(r1, r2)); ret(0 if a == b else (1 if a > b else 0xFFFFFFFF))
    elif address == 0xF03DF4: ret(0)         # sqlite3_initialize
    elif address == 0xF0532C: ret(alloc(r0)) # sqlite3_malloc64
for a in (0x4E89B8, 0x4E90FC, 0x4E8988, 0x4E8754, 0x4E89AC, 0xF03DF4, 0xF0532C):
    uc.hook_add(UC_HOOK_CODE, hook, begin=a, end=a)
def call(fn, *args):
    for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
        uc.reg_write(reg, v)
    uc.reg_write(UC_ARM_REG_SP, STACK + 0xF0000); uc.reg_write(UC_ARM_REG_LR, END)
    uc.emu_start(fn, END)
    return uc.reg_read(UC_ARM_REG_R0)
def key_bytes():
    return bytes(a ^ b for a, b in zip(lib[0x39DB6EC:0x39DB6EC + 13], lib[0x7B4A94:0x7B4A94 + 32]))
ctx, key, buf = HEAP, HEAP + 0x1000, HEAP + 0x2000


def decrypt(data: bytes) -> bytes:
    page, reserve = struct.unpack(">H", data[16:18])[0], data[20]
    brk[0] = HEAP + 0x100000
    uc.mem_write(ctx, bytes(0x454)); uc.mem_write(key, key_bytes())
    call(0xF2A760, ctx, key, 13)                                   # key setup
    uc.mem_write(ctx + 0x441, bytes([reserve])); uc.mem_write(ctx + 0x444, struct.pack("<II", page, page - reserve))
    uc.mem_write(ctx + 0x220, bytes(uc.mem_read(ctx, 0x220)))      # same key for reading and writing
    pages = []
    for n in range(1, len(data) // page + 1):
        raw = data[(n - 1) * page:n * page]
        uc.mem_write(buf, raw)
        out = call(0xF2B160, ctx, buf, n, 3)                       # the page codec, decrypting
        plain = bytearray(uc.mem_read(out or buf, page))
        if n == 1:
            plain[16:24] = raw[16:24]                              # these bytes are stored in clear
            if not plain.startswith(b"SQLite format 3"):
                raise SystemExit("this file does not open with the game's key")
        pages.append(bytes(plain))
    return b"".join(pages)


def main():
    pairs = sys.argv[1:]
    if not pairs or len(pairs) % 2:
        raise SystemExit(__doc__)
    for source, target in zip(pairs[::2], pairs[1::2]):
        plain = decrypt(Path(source).read_bytes())
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        Path(target).write_bytes(plain)
        print(f"{target}: {len(plain)} bytes")


if __name__ == "__main__":
    main()
