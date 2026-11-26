#!/usr/bin/env python3
"""Decompile the engine into decomp/src, one file per class.

    work/venv/bin/python tools/recover_symbols.py     # names, first
    work/venv/bin/python tools/decompile.py --ghidra /path/to/ghidra

A partial run (--only or --range) writes to decomp/partial/ instead, leaving the
full output alone.

Options: --only REGEX  decompile just the classes whose name matches
         --range LO HI also decompile every function in an address range
                       (for native code that has no recovered name)
The output is derived from EA's code: it stays in decomp/, which git ignores.
"""
import argparse
import json
import multiprocessing
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elfre import Lib  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DECOMP = ROOT / "decomp"
# hxcpp runtime functions that appear in nearly every method.
RUNTIME = {0x99BFA8: "hx_String", 0x991D00: "hx_alloc", 0x996604: "hx_nullReference",
           0x996B38: "hx_bindMethod", 0x996720: "hx_bindMethod2", 0x99692C: "hx_bindMethod3",
           0x995510: "hx_bindMethod4", 0x991E8C: "hx_arrayGrow", 0x995AAC: "hx_boxString",
           0x992328: "hx_stringConcat"}
# Closures, reflection and the hx::Object overrides every class has.
BOILERPLATE = re.compile(r"(_dyn$|__Field_[0-9a-f]+$|[.:]v([0-9a-f]|[0-8][0-9a-f]|9[0-9ab])$)")
LIB = None


def split_name(name: str):
    """(namespace parts, function name) for any of the three name styles."""
    if "::" in name:                                  # native C++ (RTTI or demangled)
        name = re.sub(r"\(.*", "", name)
        depth, parts, last = 0, [], 0
        for m in re.finditer(r"<|>|::", name):
            if m[0] == "<":
                depth += 1
            elif m[0] == ">":
                depth -= 1
            elif depth == 0:
                parts.append(name[last:m.start()])
                last = m.end()
        parts.append(name[last:])
    else:                                             # hxcpp: dotted
        parts = name.split(".")
    parts = [re.sub(r"[^\w<>,*~]", "_", p) or "_" for p in parts]
    return parts[:-1], parts[-1]


def source_file(namespace):
    if not namespace:
        return "src/_global.c"
    parts = [re.sub(r"<.*", "_T", p)[:100] for p in namespace]
    return "src/" + "/".join(parts) + ".c"


def string_literals(function):
    """String literals a function refers to, as (address, length)."""
    LIB.strings.clear()
    for _, _, _, note in LIB.disasm(function, 20000):
        m = re.match(r'-> (0x[0-9a-f]+) "(.*?)"', note)
        if m:
            address = int(m[1], 16)
            text = LIB.cstr(address, 400)
            if text:
                LIB.strings.add((address, len(text)))
    return list(LIB.strings)


def init():
    global LIB
    LIB = Lib()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ghidra", default=os.environ.get("GHIDRA_INSTALL_DIR"), help="Ghidra directory")
    ap.add_argument("--only", default="", help="regex on class names")
    ap.add_argument("--range", nargs=2, action="append", default=[], metavar=("LO", "HI"))
    ap.add_argument("--memory", default="12G", help="Java heap for Ghidra")
    ap.add_argument("--jdk", help="JDK for Ghidra (default: work/jdk, else the system's)")
    args = ap.parse_args()
    if not args.ghidra:
        raise SystemExit("pass --ghidra or set GHIDRA_INSTALL_DIR")

    init()
    symbols = {int(a, 16): n for a, n in json.loads((DECOMP / "symbols.json").read_text())["names"].items()}
    mangled = [n for n in symbols.values() if n.startswith("_Z")]
    plain = subprocess.run(["c++filt"], input="\n".join(mangled), capture_output=True,
                           text=True, check=True).stdout.splitlines()
    demangled = dict(zip(mangled, plain))
    ranges = [(int(a, 0), int(b, 0)) for a, b in args.range]
    starts = [s for s in LIB.starts if LIB.is_code(s)]
    wanted = set(starts) | {a for a in symbols if LIB.is_code(a)}
    ordered = sorted(wanted)

    lines, selected, taken = [], [], set()
    for i, start in enumerate(ordered):
        end = ordered[i + 1] if i + 1 < len(ordered) else start + 4
        lines.append(f"F\t{start:x}\t{min(end, start + 0x40000):x}")
        name = symbols.get(start)
        in_range = any(lo <= start < hi for lo, hi in ranges)
        if name is None and not in_range:
            continue
        namespace, short = split_name(demangled.get(name, name)) if name else ([], f"sub_{start:x}")
        decompile = in_range or (not BOILERPLATE.search(name)
                                 and (not ranges or args.only)
                                 and re.search(args.only, ".".join(namespace + [short]))
                                 and namespace[:1] not in (["std"], ["__cxxabiv1"]))
        file = ("src/_native/" + f"{start >> 16:04x}0000.c" if name is None else source_file(namespace)) if decompile else ""
        key = (tuple(namespace), short)
        if key in taken:                              # overloads and duplicate thunks
            short = f"{short}_{start:x}"
        taken.add(key)
        if name:
            lines.append(f"N\t{start:x}\t{'::'.join(namespace)}\t{short}\t{file}")
        else:
            lines.append(f"N\t{start:x}\t\t{short}\t{file}")
        if decompile:
            selected.append(start)

    print(f"{len(ordered)} functions, {len(selected)} selected; collecting string literals", flush=True)
    with multiprocessing.get_context("fork").Pool(initializer=init) as pool:
        found = {s for chunk in pool.map(string_literals, selected, chunksize=32) for s in chunk}
    plt, address = {}, next(a for a, _, _, n in LIB.sections if n == ".plt")
    end = address + next(size for _, size, _, n in LIB.sections if n == ".plt")
    while address < end:
        target = LIB.plt_name(address)
        if target:
            plt.setdefault(target, address)
        address += 4
    lines += [f"H\t{a:x}\t{n}" for a, n in RUNTIME.items()]
    lines += [f"H\t{a:x}\t{n}" for n, a in plt.items()]

    previous = 0
    for address, length in sorted(found):
        if address >= previous:
            lines.append(f"S\t{address:x}\t{length}")
            previous = address + length + 1

    out_dir = DECOMP / "partial" if args.only or args.range else DECOMP
    out_dir.mkdir(parents=True, exist_ok=True)
    worklist = out_dir / "ghidra_input.tsv"
    worklist.write_text("\n".join(lines) + "\n")
    shutil.rmtree(out_dir / "src", ignore_errors=True)
    project = ROOT / "work" / "ghidra"
    shutil.rmtree(project, ignore_errors=True)
    project.mkdir(parents=True)
    env = dict(os.environ, GHIDRA_HEADLESS_MAXMEM=args.memory)
    # A JDK unpacked into work/jdk is used when the system one is too old for Ghidra.
    local = sorted((ROOT / "work" / "jdk").glob("jdk-*/bin/javac"))
    if args.jdk or local:
        env["JAVA_HOME"] = str(args.jdk or local[-1].parent.parent)
        env["PATH"] = env["JAVA_HOME"] + "/bin:" + env["PATH"]
    log = out_dir / "ghidra.log"
    with log.open("w") as out:
        subprocess.run([Path(args.ghidra) / "support" / "analyzeHeadless", project, "FM19",
                        "-import", LIB_PATH, "-noanalysis", "-deleteProject",
                        "-scriptPath", ROOT / "tools" / "ghidra",
                        "-postScript", "ExportDecompilation.java", worklist, out_dir],
                       stdout=out, stderr=subprocess.STDOUT, env=env, check=True)
    tail = [l for l in log.read_text(errors="replace").splitlines() if "ExportDecompilation.java>" in l]
    print("\n".join(tail[-8:]))
    write_index(out_dir)


def write_index(out_dir):
    """Prefix each class file with its base class and vtable slot names."""
    data = json.loads((DECOMP / "symbols.json").read_text())
    for c in data["classes"]:
        path = out_dir / source_file(split_name(c["name"] + ".x")[0])
        if not path.is_file():
            continue
        head = [f"// class {c['name']}" + (f" : {c['base']}" if c["base"] else ""),
                f"// vtable 0x{c['vtable']:x}; virtual calls are *(*object + offset):"]
        head += [f"//   +0x{int(o):x}  {n}" for o, n in sorted(c["slot_names"].items(), key=lambda kv: int(kv[0]))]
        path.write_text("\n".join(head) + "\n" + path.read_text())


from elfre import LIB as LIB_PATH  # noqa: E402

if __name__ == "__main__":
    main()
