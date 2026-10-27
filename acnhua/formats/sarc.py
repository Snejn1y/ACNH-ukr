"""SARC (little-endian) reader/writer with exact byte round-trip for game archives."""
import struct
from dataclasses import dataclass, field

HEADER_SIZE = 0x14
DATA_ALIGN = 0x100
FILE_ALIGN = 0x100  # measured: every MSBT start in EUru archives is 0x100-aligned


def sarc_hash(name: str, key: int = 0x65) -> int:
    h = 0
    for b in name.encode("utf-8"):
        h = (h * key + b) & 0xFFFFFFFF
    return h


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


@dataclass
class Sarc:
    files: list = field(default_factory=list)  # list[tuple[str, bytes]]
    hash_key: int = 0x65


def read_sarc(data: bytes) -> Sarc:
    if data[:4] != b"SARC":
        raise ValueError("not a SARC")
    hdr, bom = struct.unpack_from("<HH", data, 4)
    if bom != 0xFEFF:
        raise ValueError("only little-endian SARC supported")
    data_off = struct.unpack_from("<I", data, 0x0C)[0]
    sfat = hdr
    if data[sfat:sfat + 4] != b"SFAT":
        raise ValueError("SFAT missing")
    sfat_hdr, count, key = struct.unpack_from("<HHI", data, sfat + 4)
    nodes = sfat + sfat_hdr
    sfnt = nodes + count * 16
    if data[sfnt:sfnt + 4] != b"SFNT":
        raise ValueError("SFNT missing")
    names = sfnt + struct.unpack_from("<H", data, sfnt + 4)[0]
    files = []
    for i in range(count):
        _h, attrs, start, end = struct.unpack_from("<IIII", data, nodes + i * 16)
        if not attrs & 0x01000000:
            raise ValueError("nameless SARC entries unsupported")
        p = names + (attrs & 0xFFFF) * 4
        name = data[p:data.index(b"\0", p)].decode("utf-8")
        files.append((name, bytes(data[data_off + start:data_off + end])))
    return Sarc(files, key)


def write_sarc(s: Sarc) -> bytes:
    entries = sorted(s.files, key=lambda f: sarc_hash(f[0], s.hash_key))  # stable
    count = len(entries)
    name_blob = bytearray()
    name_offs = []
    for name, _ in entries:
        name_offs.append(len(name_blob) // 4)
        name_blob += name.encode("utf-8") + b"\0"
        name_blob += b"\0" * (-len(name_blob) % 4)
    nodes = bytearray()
    body = bytearray()
    for (name, blob), no in zip(entries, name_offs):
        start = _align(len(body), FILE_ALIGN)
        body += b"\0" * (start - len(body))
        body += blob
        nodes += struct.pack("<IIII", sarc_hash(name, s.hash_key), 0x01000000 | no, start, start + len(blob))
    sfat = b"SFAT" + struct.pack("<HHI", 0xC, count, s.hash_key) + bytes(nodes)
    sfnt = b"SFNT" + struct.pack("<HH", 8, 0) + bytes(name_blob)
    data_off = _align(HEADER_SIZE + len(sfat) + len(sfnt), DATA_ALIGN)
    total = data_off + len(body)
    head = b"SARC" + struct.pack("<HHIIHH", HEADER_SIZE, 0xFEFF, total, data_off, 0x0100, 0)
    out = head + sfat + sfnt
    out += b"\0" * (data_off - len(out))
    return bytes(out) + bytes(body)
