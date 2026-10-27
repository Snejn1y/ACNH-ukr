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
