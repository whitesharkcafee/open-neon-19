"""Rename an APK's application id inside its compiled manifest and resources.

Java classes keep their original package; only the id Android knows the app by
(and what derives from it: permissions, provider authorities) changes.
"""
import struct

STRING_POOL, XML, TABLE, PACKAGE = 0x0001, 0x0003, 0x0002, 0x0200
UTF8 = 0x100


def _length(data, p, wide):
    """A pool string's length prefix: (value, bytes used)."""
    if wide:
        n = struct.unpack_from("<H", data, p)[0]
        if n & 0x8000:
            return (n & 0x7FFF) << 16 | struct.unpack_from("<H", data, p + 2)[0], 4
        return n, 2
    n = data[p]
    if n & 0x80:
        return (n & 0x7F) << 8 | data[p + 1], 2
    return n, 1


def _encode(text, utf8):
    if utf8:
        raw = text.encode()
        prefix = b""
        for n in (len(text), len(raw)):
            prefix += bytes([0x80 | n >> 8, n & 0xFF]) if n > 0x7F else bytes([n])
        return prefix + raw + b"\0"
    return struct.pack("<H", len(text)) + text.encode("utf-16le") + b"\0\0"


def rewrite_pool(chunk: bytes, change) -> bytes:
    """A string pool chunk with change(string) applied to every string."""
    _, header, _, count, styles, flags, start, _ = struct.unpack_from("<HHIIIIII", chunk)
    if styles:
        raise ValueError("styled string pools are not handled")
    utf8 = bool(flags & UTF8)
    offsets, body = [], b""
    for offset in struct.unpack_from(f"<{count}I", chunk, header):
        p = start + offset
        if utf8:
            _, used = _length(chunk, p, False)
            size, used2 = _length(chunk, p + used, False)
            text = chunk[p + used + used2:p + used + used2 + size].decode("utf-8", "surrogatepass")
        else:
            size, used = _length(chunk, p, True)
            text = chunk[p + used:p + used + 2 * size].decode("utf-16le", "surrogatepass")
        offsets.append(len(body))
        body += _encode(change(text), utf8)
    body += b"\0" * (-len(body) % 4)
    start = header + 4 * count
    return (struct.pack("<HHIIIIII", STRING_POOL, header, start + len(body), count, 0, flags, start, 0)
            + chunk[28:header] + struct.pack(f"<{count}I", *offsets) + body)


def set_debuggable(data: bytes) -> bytes:
    """Flip the application element's android:debuggable="false" to true."""
    out, p = bytearray(data), struct.unpack_from("<H", data, 2)[0]
    ids, found = [], 0
    while p < len(data):
        kind, header, size = struct.unpack_from("<HHI", data, p)
        if kind == 0x0180:                              # resource ids of attribute names
            ids = struct.unpack_from(f"<{(size - header) // 4}I", data, p + header)
        elif kind == 0x0102:                            # start of an element
            start, width, number = struct.unpack_from("<HHH", data, p + header + 8)
            for i in range(number):
                at = p + header + start + width * i
                name = struct.unpack_from("<I", data, at + 4)[0]
                if name < len(ids) and ids[name] == 0x0101000F:     # android:debuggable
                    struct.pack_into("<I", out, at + 16, 0xFFFFFFFF)
                    found += 1
        p += size
    if found != 1:
        raise ValueError("expected one debuggable attribute in the manifest")
    return bytes(out)


def set_max_aspect(data: bytes, ratio: float) -> bytes:
    """The game declares the widest screen it was made for (android.max_aspect, 2.1)
    and Android letterboxes it on anything wider. Declare `ratio` instead."""
    old = struct.pack("<f", 2.1)
    if data.count(old) != 1:
        raise ValueError("expected one 2.1 (android.max_aspect) in the manifest")
    return data.replace(old, struct.pack("<f", ratio))


def rename_manifest(data: bytes, old: str, new: str, classes) -> bytes:
    """classes: set of dotted Java class names, which must not be renamed."""
    kind, header, _ = struct.unpack_from("<HHI", data)
    pool_kind, _, pool_size = struct.unpack_from("<HHI", data, header)
    if kind != XML or pool_kind != STRING_POOL:
        raise ValueError("not a compiled manifest")

    def change(text):
        if text.startswith("."):                    # relative class name: pin to the old package
            return old + text if old + text in classes else text
        if (text == old or text.startswith(old + ".")) and text not in classes:
            return new + text[len(old):]
        return text

    pool = rewrite_pool(data[header:header + pool_size], change)
    rest = data[header + pool_size:]
    return struct.pack("<HHI", XML, header, header + len(pool) + len(rest)) + pool + rest


def replace_string(data: bytes, old: str, new: str) -> bytes:
    """A compiled manifest with the string `old` replaced by `new`."""
    header = struct.unpack_from("<H", data, 2)[0]
    pool_size = struct.unpack_from("<I", data, header + 4)[0]
    found = []

    def change(text):
        if text != old:
            return text
        found.append(text)
        return new

    pool = rewrite_pool(data[header:header + pool_size], change)
    if not found:
        raise ValueError(f"the manifest has no string {old}")
    rest = data[header + pool_size:]
    return struct.pack("<HHI", XML, header, header + len(pool) + len(rest)) + pool + rest


def rename_resources(data: bytes, old: str, new: str) -> bytes:
    """Rename the package in resources.arsc, so getIdentifier(.., getPackageName()) works."""
    kind, header, size = struct.unpack_from("<HHI", data)
    if kind != TABLE:
        raise ValueError("not a resource table")
    out, p = bytearray(data), header
    renamed = False
    while p < size:
        kind, _, length = struct.unpack_from("<HHI", data, p)
        if kind == PACKAGE and data[p + 12:p + 268].decode("utf-16le").rstrip("\0") == old:
            out[p + 12:p + 268] = new.encode("utf-16le").ljust(256, b"\0")
            renamed = True
        p += length
    if not renamed:
        raise ValueError(f"no resource package named {old}")
    return bytes(out)
