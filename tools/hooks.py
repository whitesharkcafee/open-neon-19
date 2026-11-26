"""Log entry into chosen functions of libFIFAMobileNeon.so (logcat tag FM19).

Each function's first instruction (it must be a "push", so it can be moved) is
replaced by a branch to a stub placed in the unused padding between .rodata and
.data.rel.ro. The stub logs function, caller, r0-r2 and resumes the function.
"""
import struct
import subprocess

CAVE = 0x3C0EFF0                  # zero padding after .rodata
CAVE_END = 0x3C0FC70
LOG_PRINT = 0x4E90CC              # __android_log_print PLT entry
TEXT_LOAD_HEADER = 52 + 2 * 32    # program header of the R+X segment

COMMON = """
    .arm
cave:
logger:                           @ lr -> word holding the function address
    push    {r4, r5, r6, lr}
    sub     sp, sp, #16
    adr     r5, cave
    ldr     r4, =CAVE
    sub     r5, r5, r4            @ load bias
    ldr     r4, [lr]              @ function
    str     r0, [sp, #4]
    str     r1, [sp, #8]
    str     r2, [sp, #12]
    ldr     r3, [sp, #52]         @ caller (lr saved by the stub)
    sub     r3, r3, r5
    str     r3, [sp]
    mov     r3, r4
    adr     r1, tag
    adr     r2, fmt
    mov     r0, #4
    ldr     ip, =LOG_PRINT
    add     ip, ip, r5
    blx     ip
    add     sp, sp, #16
    pop     {r4, r5, r6, lr}
    add     pc, lr, #4
tag:    .asciz "FM19"
fmt:    .asciz "in %x from %x r %x %x %x"
    .balign 4
    .ltorg
"""


def branch(at: int, to: int, link=False) -> int:
    return (0xEB000000 if link else 0xEA000000) | ((to - at - 8) >> 2 & 0xFFFFFF)


def patch_hooks(data: bytes, functions, workdir) -> bytes:
    source = [COMMON]
    originals = {}
    for n, f in enumerate(functions):
        first = struct.unpack_from("<I", data, f)[0]
        if first & 0xFFFF0000 != 0xE92D0000:
            raise SystemExit(f"{f:#x} does not start with push")
        originals[f] = first
        source.append(f"""
stub{n}:
    push    {{r0, r1, r2, r3, ip, lr}}
    .word   0                     @ patched: bl logger
    .word   {f:#x}
    pop     {{r0, r1, r2, r3, ip, lr}}
    .word   {first:#x}
    .word   0                     @ patched: branch back
""")
    asm, obj, raw = (workdir / f"hooks.{e}" for e in ("s", "o", "bin"))
    asm.write_text("".join(source))
    subprocess.run(["clang", "--target=armv7a-linux-androideabi", "-c", asm, "-o", obj,
                    f"-Wa,-defsym,CAVE={CAVE:#x}", f"-Wa,-defsym,LOG_PRINT={LOG_PRINT:#x}"], check=True)
    subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text", obj, raw], check=True)
    code = bytearray(raw.read_bytes())
    if CAVE + len(code) > CAVE_END or any(data[CAVE:CAVE_END]):
        raise SystemExit("hook code does not fit")
    names = subprocess.run(["llvm-nm", obj], capture_output=True, text=True, check=True).stdout
    offsets = {line.split()[2]: int(line.split()[0], 16) for line in names.splitlines() if " stub" in line}
    out = bytearray(data)
    for n, f in enumerate(functions):
        stub = CAVE + offsets[f"stub{n}"]
        if max(abs(stub - f), abs(stub - CAVE)) >= 1 << 25:
            raise SystemExit(f"{f:#x} is out of branch range of the stubs")
        back = stub + 20
        struct.pack_into("<I", code, stub + 4 - CAVE, branch(stub + 4, CAVE, link=True))
        struct.pack_into("<I", code, back - CAVE, branch(back, f + 4))
        struct.pack_into("<I", out, f, branch(f, stub))
    out[CAVE:CAVE + len(code)] = code
    size = CAVE + len(code)       # grow the executable segment over the stubs
    struct.pack_into("<II", out, TEXT_LOAD_HEADER + 16, size, size)
    return bytes(out)
