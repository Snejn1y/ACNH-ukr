"""MSBT parsing/rebuilding (UTF-16LE) plus tag markup used for translation."""
import os
import re
import struct

import zstandard

from .sarc import Sarc, read_sarc, write_sarc

PAD = 0xAB
_TAG_RE = re.compile(r"\{(/?)(\d+)\.(\d+)(?::([0-9a-f]*))?\}")


class Msbt:
    def __init__(self, header: bytes, sections: list):
        self.header = header          # first 0x20 bytes (file size patched on output)
        self.sections = sections      # list of [magic, body] in file order
        self.labels = []
        self.messages = []

    @property
    def atr1(self):
        for m, b in self.sections:
            if m == b"ATR1":
                return b
        return None

    @staticmethod
    def parse(data: bytes) -> "Msbt":
        if data[:8] != b"MsgStdBn":
            raise ValueError("not an MSBT")
        if data[8:10] != b"\xff\xfe":
            raise ValueError("only little-endian MSBT supported")
        if data[0x0C] != 1:
            raise ValueError("only UTF-16 MSBT supported")
        n = struct.unpack_from("<H", data, 0x0E)[0]
        pos = 0x20
        sections = []
        for _ in range(n):
            magic = bytes(data[pos:pos + 4])
            size = struct.unpack_from("<I", data, pos + 4)[0]
            sections.append([magic, bytes(data[pos + 0x10:pos + 0x10 + size])])
            pos += 0x10 + ((size + 15) & ~15)
        m = Msbt(bytes(data[:0x20]), sections)
        labels = {}
        for magic, body in sections:
            if magic == b"LBL1":
                slots = struct.unpack_from("<I", body, 0)[0]
                for s in range(slots):
                    cnt, off = struct.unpack_from("<II", body, 4 + s * 8)
                    p = off
                    for _ in range(cnt):
                        ln = body[p]
                        name = body[p + 1:p + 1 + ln].decode("ascii")
                        idx = struct.unpack_from("<I", body, p + 1 + ln)[0]
                        labels[idx] = name
                        p += 5 + ln
            elif magic == b"TXT2":
                cnt = struct.unpack_from("<I", body, 0)[0]
                offs = [struct.unpack_from("<I", body, 4 + k * 4)[0] for k in range(cnt)]
                offs.append(len(body))
                m.messages = [body[offs[k]:offs[k + 1]] for k in range(cnt)]
        m.labels = [labels[i] for i in range(len(labels))]
        return m

    def _txt2(self) -> bytes:
        cnt = len(self.messages)
        off = 4 + 4 * cnt
        offs = []
        for msg in self.messages:
            offs.append(off)
            off += len(msg)
        return struct.pack("<I", cnt) + struct.pack(f"<{cnt}I", *offs) + b"".join(self.messages)

    def to_bytes(self) -> bytes:
        out = bytearray()
        for magic, body in self.sections:
            if magic == b"TXT2":
                body = self._txt2()
            out += magic + struct.pack("<I", len(body)) + b"\0" * 8 + body
            out += bytes([PAD]) * (-len(out) % 16)
        head = bytearray(self.header)
        struct.pack_into("<I", head, 0x12, len(out) + 0x20)
        return bytes(head) + bytes(out)


def raw_to_markup(raw: bytes) -> str:
    if raw[-2:] != b"\0\0" or len(raw) % 2:
        raise ValueError("message must end with a UTF-16 NUL")
    units = struct.unpack(f"<{len(raw) // 2}H", raw)[:-1]
    out = []
    i, n = 0, len(units)
    while i < n:
        c = units[i]
        i += 1
        if c == 0:
            raise ValueError("embedded NUL")
        if c == 0x0E:
            group, typ, size = units[i], units[i + 1], units[i + 2]
            i += 3
            if size % 2:
                raise ValueError("odd tag parameter size")
            params = struct.pack(f"<{size // 2}H", *units[i:i + size // 2])
            i += size // 2
            out.append(f"{{{group}.{typ}:{params.hex()}}}" if params else f"{{{group}.{typ}}}")
        elif c == 0x0F:
            out.append(f"{{/{units[i]}.{units[i + 1]}}}")
            i += 2
        elif 0xD800 <= c < 0xDC00 and i < n and 0xDC00 <= units[i] < 0xE000:
            out.append(chr(0x10000 + ((c - 0xD800) << 10) + (units[i] - 0xDC00)))
            i += 1
        else:
            out.append(chr(c))
    return "".join(out)


def _plain(s: str) -> bytes:
    if "{" in s or "}" in s:
        raise ValueError(f"unbalanced or malformed braces in: {s!r}")
    return s.encode("utf-16-le", "surrogatepass")


def markup_to_raw(markup: str) -> bytes:
    out = bytearray()
    pos = 0
    for m in _TAG_RE.finditer(markup):
        out += _plain(markup[pos:m.start()])
        closing, g, t, hx = m.groups()
        g, t = int(g), int(t)
        if closing:
            if hx is not None:
                raise ValueError(f"closing tag with params: {m.group(0)}")
            out += struct.pack("<HHH", 0x0F, g, t)
        else:
            if hx is not None and len(hx) % 4:
                raise ValueError(f"tag params must be whole UTF-16 units: {m.group(0)}")
            params = bytes.fromhex(hx or "")
            out += struct.pack("<HHHH", 0x0E, g, t, len(params)) + params
        pos = m.end()
    out += _plain(markup[pos:])
    return bytes(out) + b"\0\0"


def load_archive(path) -> dict:
    with open(path, "rb") as f:
        raw = zstandard.ZstdDecompressor().decompress(f.read(), max_output_size=1 << 30)
    return {n[:-5]: Msbt.parse(d) for n, d in read_sarc(raw).files if n.endswith(".msbt")}


def save_archive(path, original_path, replaced: dict) -> tuple:
    """Writes the archive; returns (original, new) decompressed SARC sizes."""
    with open(original_path, "rb") as f:
        raw = zstandard.ZstdDecompressor().decompress(f.read(), max_output_size=1 << 30)
    sarc = read_sarc(raw)
    files = [
        (n, replaced[n[:-5]].to_bytes() if n.endswith(".msbt") and n[:-5] in replaced else d)
        for n, d in sarc.files
    ]
    new = write_sarc(Sarc(files, sarc.hash_key))
    comp = zstandard.ZstdCompressor(level=10).compress(new)
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(comp)
    os.replace(tmp, path)
    return len(raw), len(new)
