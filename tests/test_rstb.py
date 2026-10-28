import os
import shutil
from pathlib import Path

import pytest

from acnhua.build_mod import RSTB_PATH, write_size_table
from acnhua.formats.rstb import Rstb, load_rstb, yaz0_compress, yaz0_decompress

REAL = Path("romfs") / RSTB_PATH


def test_yaz0_literal_roundtrip():
    for data in (b"", b"a", b"12345678", b"123456789", os.urandom(1000)):
        assert yaz0_decompress(yaz0_compress(data)) == data


def test_rstb_get_set():
    import struct
    import zlib
    data = b"RSTC" + struct.pack("<II", 1, 0) + struct.pack("<III", zlib.crc32(b"a/b"), 10, 0)
    t = Rstb(data)
    assert t.get("a/b") == 10 and t.get("x") is None
    t.set("a/b", 99)
    assert t.get("a/b") == 99
    with pytest.raises(KeyError):
        t.set("x", 1)


@pytest.fixture()
def real_table():
    if not REAL.is_file():
        pytest.skip("size table not found")
    return REAL


def test_real_table_has_message_entries(real_table):
    t = load_rstb(real_table)
    assert t.get("Message/LayoutMsg_EUru.sarc") == 144800


def test_write_size_table_raises_only_grown(tmp_path, real_table):
    rom = tmp_path / "romfs"
    (rom / RSTB_PATH).parent.mkdir(parents=True)
    shutil.copy(real_table, rom / RSTB_PATH)
    write_size_table(rom, tmp_path / "mod", {"LayoutMsg_EUru.sarc": (144288, 147872),
                                              "Tutorials_EUru.sarc": (112880, 112304)})
    t = load_rstb(tmp_path / "mod" / RSTB_PATH)
    assert t.get("Message/LayoutMsg_EUru.sarc") == 144800 + 147872 - 144288
    assert t.get("Message/Tutorials_EUru.sarc") == 113408
    assert t.get("Message/Dialog_EUru.sarc") == 214944
