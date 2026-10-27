"""Розпаковує romfs/Message/*.sarc.zs (zstd -> SARC -> MSBT) у текст.

Результат:
  texts/<lang>/<Archive>/<file>.txt   — "label<TAB>текст" (переноси рядків як \\n)
  texts/en_ru.csv                     — file, label, USen, EUru (UTF-8 з BOM, для Excel)

Керівні теги MSBT виводяться як {group.type:hexparams}, закриваючі — {/group.type}.

Запуск: python -I tools/msbt_dump.py [romfs/Message] [texts]
"""
import csv
import struct
import sys
from pathlib import Path

import zstandard

LANGS = ["USen", "EUru"]


def parse_sarc(data):
    assert data[:4] == b"SARC", "not a SARC"
    bom = struct.unpack_from("<H", data, 6)[0]
    e = "<" if bom == 0xFEFF else ">"
    data_off = struct.unpack_from(e + "I", data, 0x0C)[0]
    hdr_size = struct.unpack_from(e + "H", data, 4)[0]
    sfat = hdr_size
    assert data[sfat:sfat + 4] == b"SFAT"
    sfat_hdr, node_count = struct.unpack_from(e + "HH", data, sfat + 4)
    nodes_off = sfat + sfat_hdr
    sfnt = nodes_off + node_count * 16
    assert data[sfnt:sfnt + 4] == b"SFNT"
    names_off = sfnt + struct.unpack_from(e + "H", data, sfnt + 4)[0]
    files = {}
    for i in range(node_count):
        _hash, attrs, start, end = struct.unpack_from(e + "IIII", data, nodes_off + i * 16)
        if attrs & 0x01000000:
            p = names_off + (attrs & 0xFFFF) * 4
            name = data[p:data.index(b"\0", p)].decode("utf-8")
        else:
            name = f"{_hash:08x}.bin"
        files[name] = data[data_off + start:data_off + end]
    return files


def decode_text(raw, e):
    """UTF-16 рядок з тегами 0x0E/0x0F -> читабельний текст."""
    out = []
    i = 0
    u16 = e + "H"
    while i + 1 < len(raw):
        c = struct.unpack_from(u16, raw, i)[0]
        i += 2
        if c == 0:
            break
        if c == 0x0E:
            group, typ, size = struct.unpack_from(e + "HHH", raw, i)
            i += 6
            params = raw[i:i + size]
            i += size
            out.append(f"{{{group}.{typ}:{params.hex()}}}" if params else f"{{{group}.{typ}}}")
        elif c == 0x0F:
            group, typ = struct.unpack_from(e + "HH", raw, i)
            i += 4
            out.append(f"{{/{group}.{typ}}}")
        elif 0xD800 <= c < 0xDC00 and i + 1 < len(raw):
            lo = struct.unpack_from(u16, raw, i)[0]
            i += 2
            out.append(chr(0x10000 + ((c - 0xD800) << 10) + (lo - 0xDC00)))
        else:
            out.append(chr(c))
    return "".join(out)


def parse_msbt(data):
    assert data[:8] == b"MsgStdBn", "not an MSBT"
    e = "<" if data[8:10] == b"\xff\xfe" else ">"
    encoding = data[0x0C]
    assert encoding == 1, f"unsupported encoding {encoding}"
    section_count = struct.unpack_from(e + "H", data, 0x0E)[0]
    pos = 0x20
    labels, texts = {}, []
    for _ in range(section_count):
        magic = data[pos:pos + 4]
        size = struct.unpack_from(e + "I", data, pos + 4)[0]
        body = pos + 0x10
        if magic == b"LBL1":
            slots = struct.unpack_from(e + "I", data, body)[0]
            for s in range(slots):
                cnt, off = struct.unpack_from(e + "II", data, body + 4 + s * 8)
                p = body + off
                for _ in range(cnt):
                    ln = data[p]
                    name = data[p + 1:p + 1 + ln].decode("ascii", "replace")
                    idx = struct.unpack_from(e + "I", data, p + 1 + ln)[0]
                    labels[idx] = name
                    p += 1 + ln + 4
        elif magic == b"TXT2":
            cnt = struct.unpack_from(e + "I", data, body)[0]
            offs = [struct.unpack_from(e + "I", data, body + 4 + k * 4)[0] for k in range(cnt)]
            offs.append(size)
            texts = [decode_text(data[body + offs[k]:body + offs[k + 1]], e) for k in range(cnt)]
        pos = body + ((size + 15) & ~15)
    return [(labels.get(i, f"#{i}"), t) for i, t in enumerate(texts)]


def main():
    msg_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "romfs/Message")
    out_dir = Path(sys.argv[2] if len(sys.argv) > 2 else "texts")
    dctx = zstandard.ZstdDecompressor()

    # table[(archive/file, label)][lang] = text, порядок збережено
    table = {}
    for lang in LANGS:
        n_files = n_lines = 0
        for arc_path in sorted(msg_dir.glob(f"*_{lang}.sarc.zs")):
            arc = arc_path.name[: -len(f"_{lang}.sarc.zs")]
            sarc = parse_sarc(dctx.decompress(arc_path.read_bytes(), max_output_size=1 << 30))
            for name, blob in sorted(sarc.items()):
                if not name.endswith(".msbt"):
                    continue
                entries = parse_msbt(blob)
                rel = f"{arc}/{name[:-5]}"
                dest = out_dir / lang / f"{rel}.txt"
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("w", encoding="utf-8", newline="\n") as f:
                    for label, text in entries:
                        f.write(f"{label}\t{text.replace(chr(10), chr(92) + 'n')}\n")
                for label, text in entries:
                    table.setdefault((rel, label), {})[lang] = text
                n_files += 1
                n_lines += len(entries)
        print(f"{lang}: {n_files} MSBT, {n_lines} рядків")

    csv_path = out_dir / "en_ru.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "label"] + LANGS)
        for (rel, label), by_lang in table.items():
            w.writerow([rel, label] + [by_lang.get(l, "") for l in LANGS])
    print(f"{csv_path}: {len(table)} рядків")


if __name__ == "__main__":
    main()
