#!/usr/bin/env python3
"""Can the 2019 engine understand animation data from a newer FC Mobile build?

Decompresses every "chunkref" ANT bundle in the newer base.apk, collects the
type and field names from its reflection section (GD.REFL) and looks each one up
in the 2019 native library. Name presence is evidence, not proof, that the
layouts are usable.

Usage: check_ant_compat.py [newer base.apk] [2019 original.apk]
"""
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def refpack(d):
    assert d[1]==0xfb
    fl=d[0]; n=4 if fl&0x80 else 3
    p=2+(n if fl&1 else 0); size=int.from_bytes(d[p:p+n],'big'); p+=n; o=bytearray()
    while True:
        a=d[p]
        if a<0x80: b=d[p+1];p+=2; lit=a&3; ln=((a&0x1c)>>2)+3; off=((a&0x60)<<3)+b+1
        elif a<0xc0: b,c=d[p+1],d[p+2];p+=3; lit=b>>6; ln=(a&0x3f)+4; off=((b&0x3f)<<8)+c+1
        elif a<0xe0: b,c,e=d[p+1:p+4];p+=4; lit=a&3; ln=((a&0x0c)<<6)+e+5; off=((a&0x10)<<12)+(b<<8)+c+1
        elif a<0xfc: p+=1; k=((a&0x1f)<<2)+4; o+=d[p:p+k]; p+=k; continue
        else: p+=1; o+=d[p:p+(a&3)]; break
        o+=d[p:p+lit]; p+=lit
        for _ in range(ln): o.append(o[-off])
    assert len(o)==size,(len(o),size); return bytes(o)
def unchunk(d):
    total,csz,count=struct.unpack('>III',d[12:24]); o=bytearray(); p=36
    for i in range(count):
        for q in range(p,p+64):
            l,t=struct.unpack('>II',d[q:q+8])
            if (t==2 and d[q+8:q+10]==b'\x10\xfb') or (t==4 and 0<l<=csz): break
        else: raise ValueError(f'block {i} at {p}: {d[p:p+32].hex()}')
        b=d[q+8:q+8+l]; o+=refpack(b) if t==2 else b; p=q+8+l
    assert len(o)==total,(len(o),total); return bytes(o)

def main():
    donor = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "ref27" / "base.apk"
    old = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "apk" / "original.apk"
    lib = zipfile.ZipFile(old).read("lib/armeabi-v7a/libFIFAMobileNeon.so")
    names, bundles = set(), 0
    with zipfile.ZipFile(donor) as z:
        for info in z.infolist():
            data = z.read(info)
            if not data.startswith(b"chunkref"):
                continue
            u = unchunk(data)
            r = u.find(b"GD.REFLb")
            size = struct.unpack(">I", u[r + 8:r + 12])[0]
            names |= set(re.findall(rb"(?<=\0)[A-Za-z_][A-Za-z0-9_:]{2,}(?=\0)", u[r:r + size]))
            bundles += 1
    missing = sorted(n for n in names if n + b"\0" not in lib)
    print(f"{bundles} bundles, {len(names)} identifiers, {len(missing)} absent from the 2019 library")
    print([m.decode() for m in missing])


if __name__ == "__main__":
    main()
