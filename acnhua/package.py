"""Packs the built mod: the archive of a release and the tree of the `console` branch.

Kefir Hub reads two small files (https://github.com/rashevskyv/kefir-hub):
- the passport enabled_Ukrainian/kefir_translation.json: name and version in the list of mods. The
  romfs stays at the top of the game's folder: plain Atmosphère reads it only there, and for the Hub
  a folder without a romfs names the mod whose files are at the top;
- config/kefir/folder_sync.d/*.json: the GitHub folder the Hub updates the mod from. It is the whole
  /atmosphere, so the keyboard patch in exefs_patches is updated too.
"""
import json
import re
import shutil
import zipfile
from pathlib import Path

TITLE_ID = "01006F8002326000"
REPO = "Snejn1y/ACNH-ukr"
BRANCH = "console"
GAME_DIR = f"atmosphere/contents/{TITLE_ID}"
PASSPORT = f"{GAME_DIR}/enabled_Ukrainian/kefir_translation.json"
SYNC_FILE = f"config/kefir/folder_sync.d/{REPO.replace('/', '-')}.json"
# only these folders of mod/ are shipped, whatever else lies there
SHIPPED = (f"{GAME_DIR}/romfs", "atmosphere/exefs_patches/acnh_ua_keyboard")


def passport(version: str) -> str:
    # the Hub shows nothing for a longer version or other characters
    if not re.fullmatch(r"[0-9A-Za-z.]{1,16}", version):
        raise ValueError(f"version {version!r}: 1-16 Latin letters, digits and dots")
    return json.dumps({"format": 1, "title_id": TITLE_ID, "translation": {
        "name": "Українізація", "lang": "uk", "version": version}}, ensure_ascii=False, indent=2) + "\n"


def sync_entry() -> str:
    return json.dumps({"name": "Animal Crossing: українською", "repo": REPO, "branch": BRANCH,
                       "remote_dir": "atmosphere", "local_dir": "/atmosphere"},
                      ensure_ascii=False, indent=2) + "\n"


def shipped_files(mod: Path, version: str) -> dict:
    """{path on the SD card: bytes}, sorted."""
    files = {PASSPORT: passport(version).encode(), SYNC_FILE: sync_entry().encode()}
    for folder in SHIPPED:
        found = [p for p in (mod / folder).rglob("*") if p.is_file()]
        if not found:
            raise FileNotFoundError(f"{mod / folder} is empty: build the mod first")
        files.update({p.relative_to(mod).as_posix(): p.read_bytes() for p in found})
    return dict(sorted(files.items()))


def pack(mod: Path, version: str) -> Path:
    """Write mod/ACNH-UA-v<version>.zip and mod/console (the tree of the `console` branch)."""
    files = shipped_files(mod, version)
    out = mod / f"ACNH-UA-v{version}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    tree = mod / "console"
    if tree.exists():
        shutil.rmtree(tree)
    for name, data in files.items():
        if name.startswith("atmosphere/"):
            dst = tree / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
    return out
