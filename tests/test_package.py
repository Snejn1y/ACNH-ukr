import json
import zipfile

import pytest

from acnhua.package import GAME_DIR, PASSPORT, SYNC_FILE, pack, passport


def _mod(tmp_path):
    for name in (f"{GAME_DIR}/romfs/Message/A.zs", "atmosphere/exefs_patches/acnh_ua_keyboard/X.ips",
                 f"{GAME_DIR}.zip", "atmosphere.zip"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(name.encode())
    return tmp_path


def test_pack_ships_the_mod_and_the_two_hub_files(tmp_path):
    mod = _mod(tmp_path)
    (mod / "console/atmosphere").mkdir(parents=True)
    (mod / "console/atmosphere/old").write_bytes(b"")
    with zipfile.ZipFile(pack(mod, "1.2.2")) as z:
        names = set(z.namelist())
        meta, sync = json.loads(z.read(PASSPORT)), json.loads(z.read(SYNC_FILE))
    assert names == {f"{GAME_DIR}/romfs/Message/A.zs", "atmosphere/exefs_patches/acnh_ua_keyboard/X.ips",
                     PASSPORT, SYNC_FILE}
    assert meta["translation"]["version"] == "1.2.2"
    # what the Hub downloads is what the archive puts on the card
    tree = mod / "console" / sync["remote_dir"]
    got = {f"{sync['local_dir'][1:]}/{p.relative_to(tree).as_posix()}" for p in tree.rglob("*") if p.is_file()}
    assert got == names - {SYNC_FILE}


@pytest.mark.parametrize("bad", ["", "1.2.3.4.5.6.7.8.9", "1.2 b", "1.2-бета"])
def test_version_the_hub_would_not_show(bad):
    with pytest.raises(ValueError):
        passport(bad)


def test_pack_without_a_build(tmp_path):
    with pytest.raises(FileNotFoundError):
        pack(tmp_path, "1.2.2")
