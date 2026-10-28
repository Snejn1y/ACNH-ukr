"""ResourceSizeTable (Yaz0-compressed RSTC): the game allocates each resource's load buffer from it.

A Message archive that decompresses larger than its table entry crashes the game at boot, so the
mod ships a copy of the table with the grown entries raised.
"""
import struct
import zlib

ENTRY_SIZE = 12   # crc32(path), size, unknown; RSTC header is magic, crc count, name count


def yaz0_decompress(src: bytes) -> bytes:
    if src[:4] != b"Yaz0":
        raise ValueError("not Yaz0")
    size = struct.unpack_from(">I", src, 4)[0]
    dst = bytearray()
    sp = 16
    while len(dst) < size:
        code = src[sp]
        sp += 1
        for bit in range(8):
            if len(dst) >= size:
                break
            if code & (0x80 >> bit):
                dst.append(src[sp])
                sp += 1
                continue
            b1, b2 = src[sp], src[sp + 1]
            sp += 2
            dist = ((b1 & 0xF) << 8 | b2) + 1
            n = b1 >> 4
            if n == 0:
                n = src[sp] + 0x12
                sp += 1
            else:
                n += 2
            for _ in range(n):
                dst.append(dst[-dist])
    return bytes(dst)


def yaz0_compress(data: bytes) -> bytes:
    """Literal-only Yaz0: valid for any decoder, ~12% larger than the input."""
    out = bytearray(b"Yaz0" + struct.pack(">I", len(data)) + bytes(8))
    for i in range(0, len(data), 8):
        chunk = data[i:i + 8]
        out.append((0xFF << (8 - len(chunk))) & 0xFF)
        out += chunk
    return bytes(out)


class Rstb:
    def __init__(self, data: bytes):
        if data[:4] != b"RSTC":
            raise ValueError("not an RSTC table")
        self.data = bytearray(data)
        crc_n = struct.unpack_from("<I", data, 4)[0]
        self._offs = {struct.unpack_from("<I", data, 12 + ENTRY_SIZE * i)[0]: 16 + ENTRY_SIZE * i
                      for i in range(crc_n)}

    def get(self, path: str):
        off = self._offs.get(zlib.crc32(path.encode()))
        return None if off is None else struct.unpack_from("<I", self.data, off)[0]

    def set(self, path: str, size: int):
        off = self._offs.get(zlib.crc32(path.encode()))
        if off is None:
            raise KeyError(path)
        struct.pack_into("<I", self.data, off, size)


def load_rstb(path) -> Rstb:
    with open(path, "rb") as f:
        return Rstb(yaz0_decompress(f.read()))


def save_rstb(path, table: Rstb):
    with open(path, "wb") as f:
        f.write(yaz0_compress(bytes(table.data)))
