"""Write the engine's "EB" (version 3) archives, the form it mounts downloaded
files in. Layout, big-endian, checked against the released game's archives:

    0   "EB", u16 3, u32 files, 00 10 04 00, u32 names at, u32 names length,
        u8 name record, u8 folder record, u16 folders, u64 size, 16 zeros
    48  per file, by hash: u32 offset / 16, u32 0, u32 size, u32 hash of its path
        (djb2); then a byte per file (0), padded to 16
    names: u16 folder, name, zeros; padded; folders: path, zeros; padded; data
"""
import struct


def align(n: int) -> int:
    return (n + 15) & ~15


def djb2(path: str) -> int:
    value = 5381
    for c in path.encode():
        value = (value * 33 + c) & 0xFFFFFFFF
    return value


def unpack(data: bytes) -> dict:
    """{"folder/name": bytes} of an archive."""
    count, names_at, _, record, folder_record, folders = (
        struct.unpack_from(">I", data, 4)[0], *struct.unpack_from(">IIBBH", data, 12))
    folders_at = names_at + align(record * count)
    table = [data[folders_at + folder_record * i:][:folder_record].split(b"\0")[0].decode()
             for i in range(folders)]
    out = {}
    for i in range(count):
        offset, _, size, _ = struct.unpack_from(">IIII", data, 48 + 16 * i)
        entry = data[names_at + record * i:][:record]
        folder = table[struct.unpack_from(">H", entry)[0]]
        out[f"{folder}/{entry[2:].split(bytes(1))[0].decode()}"] = data[16 * offset:16 * offset + size]
    return out


def pack(files: dict) -> bytes:
    """{"folder/name": bytes} -> archive."""
    paths = sorted(files, key=djb2)
    split = [p.rsplit("/", 1) for p in paths]
    folders = sorted({folder for folder, _ in split})
    record = 3 + max(len(name) for _, name in split)
    folder_record = 1 + max(map(len, folders))
    names_at = 48 + 16 * len(paths) + align(len(paths))
    names_length = align(record * len(paths)) + align(folder_record * len(folders))
    at = names_at + names_length
    entries, body = bytearray(), bytearray()
    for path in paths:
        entries += struct.pack(">IIII", at // 16, 0, len(files[path]), djb2(path))
        padded = files[path] + bytes(align(len(files[path])) - len(files[path]))
        body += padded
        at += len(padded)
    names = b"".join(struct.pack(">H", folders.index(f)) + n.encode().ljust(record - 2, b"\0") for f, n in split)
    table = b"".join(f.encode().ljust(folder_record, b"\0") for f in folders)
    head = (b"EB" + struct.pack(">HI", 3, len(paths)) + bytes((0, 0x10, 4, 0))
            + struct.pack(">IIBBHQ", names_at, names_length, record, folder_record, len(folders), at) + bytes(16))
    return (head + bytes(entries) + bytes(align(len(paths))) + names.ljust(align(len(names)), b"\0")
            + table.ljust(align(len(table)), b"\0") + bytes(body))
