"""Ukrainian letters on the game's built-in keyboard (Atmosphère exefs patch).

The game links its own copy of the software keyboard; every layout is a UTF-16 table in main's
.rodata. The Russian one (ЙЦУКЕН) becomes Ukrainian in place, like the standard Ukrainian layout:
ъ→ї ы→і э→є ё→' (both cases), and ґ/Ґ take the places of ` and ~ on that layout's symbols page.

    python -E -X utf8 tools/kbd_patch.py <decompressed main.bin> <build id hex, NSO header 0x40>
(game 3.0.3: main build id FF1D1C05670DB6021C85B624A710B963) <out dir>
writes <out dir>/<BUILD ID>.ips (IPS32: offsets are NSO offsets, i.e. image offset + 0x100).
"""
import struct
import sys
from pathlib import Path

RU_LOWER = "1234567890ъйцукенгшщзхфывапролджэячсмитьбюё."
RU_UPPER = '!?":;()-_@ЪЙЦУКЕНГШЩЗХФЫВАПРОЛДЖЭЯЧСМИТЬБЮЁ,'
SYMBOLS = r"1234567890-!@#$%^&*()_~`=\+{}|[]"
SWAP = str.maketrans({"ъ": "ї", "ы": "і", "э": "є", "ё": "'",
                      "Ъ": "Ї", "Ы": "І", "Э": "Є", "Ё": "'"})
NSO_HEADER = 0x100


def patch_table(img: bytes) -> list:
    """[(image offset, new bytes)] for the Russian layout; raises unless found exactly once."""
    at = img.find(RU_LOWER.encode("utf-16-le"))
    if at < 0 or img.find(RU_LOWER.encode("utf-16-le"), at + 1) >= 0:
        raise SystemExit("Russian layout not found exactly once: another game version?")
    out = [(at, RU_LOWER.translate(SWAP).encode("utf-16-le"))]
    up = img.find(RU_UPPER.encode("utf-16-le"), at)
    if not 0 < up - at < 0x200:
        raise SystemExit("upper-case rows not next to the lower ones")
    out.append((up, RU_UPPER.translate(SWAP).encode("utf-16-le")))
    sym = img.find(SYMBOLS.encode("utf-16-le"), up)
    if not 0 < sym - up < 0x200:
        raise SystemExit("symbols page not next to the letters")
    out.append((sym, SYMBOLS.replace("~`", "ґҐ").encode("utf-16-le")))
    return out


def ips32(patches) -> bytes:
    body = b"".join(struct.pack(">IH", off + NSO_HEADER, len(data)) + data for off, data in patches)
    return b"IPS32" + body + b"EEOF"


def main():
    img = Path(sys.argv[1]).read_bytes()
    # Atmosphère: the module id in hex, trailing zero bytes may be trimmed (even length)
    build_id = sys.argv[2].upper()
    while build_id.endswith("00"):
        build_id = build_id[:-2]
    out = Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    patches = patch_table(img)
    (out / f"{build_id}.ips").write_bytes(ips32(patches))
    for off, data in patches:
        print(hex(off), data.decode("utf-16-le"))


if __name__ == "__main__":
    main()
