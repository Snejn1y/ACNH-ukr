"""Pairs USen/EUru MSBT messages into translation corpus entries."""
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .formats.msbt import load_archive, raw_to_markup


@dataclass
class Entry:
    archive: str
    file: str   # path inside the SARC, without .msbt
    label: str
    en: str     # markup
    ru: str     # markup


def iter_corpus(message_dir: Path) -> Iterator[Entry]:
    message_dir = Path(message_dir)
    for us_path in sorted(message_dir.glob("*_USen.sarc.zs")):
        archive = us_path.name[: -len("_USen.sarc.zs")]
        ru_path = message_dir / f"{archive}_EUru.sarc.zs"
        if not ru_path.is_file():
            continue
        us, ru = load_archive(us_path), load_archive(ru_path)
        for fname in sorted(us):
            if fname not in ru:
                continue
            ru_map = dict(zip(ru[fname].labels, ru[fname].messages))
            for label, raw in zip(us[fname].labels, us[fname].messages):
                if label in ru_map:
                    yield Entry(archive, fname, label, raw_to_markup(raw), raw_to_markup(ru_map[label]))


SWKBD_ARCHIVE = "Swkbd"
SWKBD_FILES = ("swkbd", "common")


def swkbd_path(romfs_root, lang: str, name: str) -> Path:
    return Path(romfs_root) / "Swkbd" / "message" / lang / f"{name}.msbt.szs"


def load_swkbd(romfs_root, lang: str, name: str):
    """The game's own software keyboard messages (a Yaz0-compressed MSBT, not a SARC)."""
    from .formats.msbt import Msbt
    from .formats.rstb import yaz0_decompress
    return Msbt.parse(yaz0_decompress(swkbd_path(romfs_root, lang, name).read_bytes()))


def iter_swkbd(romfs_root) -> Iterator[Entry]:
    """Keyboard labels and dialogs whose Russian text has Cyrillic (the rest is shared symbols)."""
    for name in SWKBD_FILES:
        if not swkbd_path(romfs_root, "EUru", name).is_file():
            continue
        us, ru = load_swkbd(romfs_root, "USen", name), load_swkbd(romfs_root, "EUru", name)
        ru_map = dict(zip(ru.labels, ru.messages))
        for label, raw in zip(us.labels, us.messages):
            r = raw_to_markup(ru_map.get(label, b""))
            if label in ru_map and any("Ѐ" <= ch <= "ӿ" for ch in r):
                yield Entry(SWKBD_ARCHIVE, name, label, raw_to_markup(raw), r)
