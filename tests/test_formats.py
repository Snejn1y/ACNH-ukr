import struct

import pytest
import zstandard

from acnhua.formats.msbt import Msbt, markup_to_raw, raw_to_markup
from acnhua.formats.sarc import Sarc, read_sarc, write_sarc
from acnhua.formats import msbt as msbt_mod


def zstd_decompress(b):
    return zstandard.ZstdDecompressor().decompress(b, max_output_size=1 << 30)


def test_sarc_roundtrip_all_ru(romfs_message):
    for p in romfs_message.glob("*_EUru.sarc.zs"):
        raw = zstd_decompress(p.read_bytes())
        assert write_sarc(read_sarc(raw)) == raw, p.name


def test_msbt_roundtrip_all_ru(romfs_message):
    n = 0
    for p in romfs_message.glob("*_EUru.sarc.zs"):
        for name, data in read_sarc(zstd_decompress(p.read_bytes())).files:
            assert Msbt.parse(data).to_bytes() == data, name
            n += 1
    assert n == 3086


def test_markup_roundtrip_all_ru(romfs_message):
    for p in romfs_message.glob("*_EUru.sarc.zs"):
        for name, data in read_sarc(zstd_decompress(p.read_bytes())).files:
            for i, m in enumerate(Msbt.parse(data).messages):
                assert markup_to_raw(raw_to_markup(m)) == m, (p.name, name, i)


def test_msbt_replace_message_changes_only_txt2(romfs_message):
    p = next(iter(sorted(romfs_message.glob("*_EUru.sarc.zs"))))
    name, data = next(
        (n, d) for n, d in read_sarc(zstd_decompress(p.read_bytes())).files if n.endswith(".msbt")
    )
    m = Msbt.parse(data)
    old_atr = m.atr1
    new = markup_to_raw("Тест")
    m.messages[0] = new
    m2 = Msbt.parse(m.to_bytes())
    assert m2.labels == Msbt.parse(data).labels
    assert m2.atr1 == old_atr
    assert m2.messages[0] == new
    assert m2.messages[1:] == Msbt.parse(data).messages[1:]


def test_sarc_synthetic_roundtrip():
    s = Sarc([("b.msbt", b"x" * 5), ("a.msbt", b"y" * 300)])
    out = write_sarc(s)
    s2 = read_sarc(out)
    assert dict(s2.files) == dict(s.files)
    assert write_sarc(s2) == out
    assert struct.unpack_from("<I", out, 0x0C)[0] % 0x100 == 0


def test_markup_basic():
    raw = "A".encode("utf-16-le") + struct.pack("<HHHH", 0x0E, 1, 2, 2) + b"\x01\x02" \
        + struct.pack("<HHH", 0x0F, 110, 14) + b"\0\0"
    assert raw_to_markup(raw) == "A{1.2:0102}{/110.14}"
    assert markup_to_raw("A{1.2:0102}{/110.14}") == raw


def test_markup_surrogates():
    s = "a\U0001F600b"
    assert markup_to_raw(s) == s.encode("utf-16-le") + b"\0\0"
    assert raw_to_markup(markup_to_raw(s)) == s


@pytest.mark.parametrize("bad", ["{", "}", "a{1.2", "{x}", "a}b", "{1.2:zz}"])
def test_markup_unbalanced(bad):
    with pytest.raises(ValueError):
        markup_to_raw(bad)


def test_archive_roundtrip(romfs_message, tmp_path):
    p = sorted(romfs_message.glob("*_EUru.sarc.zs"))[0]
    arc = msbt_mod.load_archive(p)
    out = tmp_path / p.name
    msbt_mod.save_archive(out, p, {})
    assert zstd_decompress(out.read_bytes()) == zstd_decompress(p.read_bytes())
    k = next(iter(arc))
    arc[k].messages[0] = markup_to_raw("Тест")
    msbt_mod.save_archive(out, p, {k: arc[k]})
    assert msbt_mod.load_archive(out)[k].messages[0] == markup_to_raw("Тест")
