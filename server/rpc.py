"""Wire format of POST <rpcBase>/game/batch.

Protostuff-style protobuf: nested messages are groups (wire types 3 and 4).

    BatchCollection          1: Batch (repeated group), 2: batch id
    Batch                    1: path, 2: payload, 3: checksum, 4: retry flag, 5: time/id
    BatchResponseCollection  1: BatchResponse (repeated group)
    BatchResponse            1: status, 2: payload, 3: checksum

Request payloads carry padding: <message> + 5 random bytes + marker + 5 random
bytes. Marker 0xF4 means the client has no obfuscator yet, 0x19 that it has one.

Reply payloads: while the client has no obfuscator, it treats the first payload
it decodes as <message> + 5 bytes + 4-byte obfuscation key + 5 bytes, and builds
the obfuscator from that key. Every later payload is the bare message. (Our APK
keeps obfuscation switched off, so the key's value does not matter.)
"""
import os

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
    """Strip request padding. Returns (message, client has an obfuscator)."""
    size = len(payload) - 2 * GARBAGE - 1
    if size >= 0 and payload[size + GARBAGE] in (PLAIN, OBFUSCATED):
        return payload[:size], payload[size + GARBAGE] == OBFUSCATED
    return payload, False


def add_key(message: bytes, key: bytes = bytes(4)) -> bytes:
    """Wrap the payload from which the client reads its obfuscation key."""
    return message + os.urandom(GARBAGE) + key + os.urandom(GARBAGE)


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


def build_response(replies, first_contact: bool = False) -> bytes:
    """replies: iterable of (status, payload bytes), in request order.
    first_contact: the request showed that the client has no obfuscator yet."""
    out = []
    for status, payload in replies:
        if first_contact:
            payload, first_contact = add_key(payload), False
        out.append(group(1, integer(1, status) + blob(2, payload)))
    return b"".join(out)


def session(token: str) -> bytes:
    """com.playfish.kiwi.model.system.CreateSessionResult:
    1: session, 2: lowSpecWarningActivated, 3: lowSpecWarningPopupShown,
    4: isDeviceAboveMinSpec."""
    return blob(1, token) + integer(2, 0) + integer(3, 0) + integer(4, 1)


def system_settings(values: dict) -> bytes:
    """com.playfish.kiwi.model.system.SystemSettings:
    1: SystemSetting (repeated group) {1: name, 2: value}."""
    return b"".join(group(1, blob(1, name) + blob(2, str(value))) for name, value in values.items())
