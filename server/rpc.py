"""Wire format of POST <rpcBase>/game/batch.

Protostuff-style protobuf: nested messages are groups (wire types 3 and 4).

    BatchCollection          1: Batch (repeated group), 2: batch id
    Batch                    1: path, 2: payload, 3: checksum, 4: retry flag, 5: time/id
    BatchResponseCollection  1: BatchResponse (repeated group)
    BatchResponse            1: status, 2: payload, 3: checksum

Request payloads carry padding: <message> + 5 random bytes + marker + 5 random
bytes, where marker 0xF4 means "not obfuscated" and 0x19 "obfuscated".
"""
GARBAGE = 5
PLAIN, OBFUSCATED = 0xF4, 0x19


def varint(value: int) -> bytes:
    value &= (1 << 64) - 1
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def read_varint(buf: bytes, i: int):
    value = shift = 0
    while True:
        byte = buf[i]
        i += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, i


def decode(buf: bytes, i: int = 0, group: int = 0):
    """Return ([(field, value)], next offset). Groups decode to nested lists."""
    fields = []
    while i < len(buf):
        tag, i = read_varint(buf, i)
        field, wire = tag >> 3, tag & 7
        if wire == 4:
            if field != group:
                raise ValueError("mismatched group end")
            return fields, i
        if wire == 0:
            value, i = read_varint(buf, i)
        elif wire == 1:
            value, i = buf[i:i + 8], i + 8
        elif wire == 2:
            size, i = read_varint(buf, i)
            if i + size > len(buf):
                raise ValueError("truncated field")
            value, i = buf[i:i + size], i + size
        elif wire == 3:
            value, i = decode(buf, i, field)
        elif wire == 5:
            value, i = buf[i:i + 4], i + 4
        else:
            raise ValueError(f"bad wire type {wire}")
        fields.append((field, value))
    if group:
        raise ValueError("unterminated group")
    return fields, i


def integer(field: int, value: int) -> bytes:
    return varint(field << 3) + varint(value)


def blob(field: int, value) -> bytes:
    if isinstance(value, str):
        value = value.encode()
    return varint(field << 3 | 2) + varint(len(value)) + value


def group(field: int, body: bytes) -> bytes:
    return varint(field << 3 | 3) + body + varint(field << 3 | 4)


def unpad(payload: bytes):
    """Strip request padding. Returns (message, obfuscated)."""
    size = len(payload) - 2 * GARBAGE - 1
    if size >= 0 and payload[size + GARBAGE] in (PLAIN, OBFUSCATED):
        return payload[:size], payload[size + GARBAGE] == OBFUSCATED
    return payload, False


def parse_request(body: bytes):
    """Return (batch id, [{path, payload, obfuscated}])."""
    batch_id, batches = 0, []
    for field, value in decode(body)[0]:
        if field == 1:
            item = dict(value)
            payload, obfuscated = unpad(item.get(2, b""))
            batches.append({"path": item[1].decode(), "payload": payload, "obfuscated": obfuscated})
        elif field == 2:
            batch_id = value
    return batch_id, batches


def build_response(replies) -> bytes:
    """replies: iterable of (status, payload bytes), in request order."""
    return b"".join(group(1, integer(1, status) + blob(2, payload)) for status, payload in replies)
