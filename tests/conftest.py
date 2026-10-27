import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def romfs_message():
    p = Path("romfs/Message")
    if not p.is_dir():
        pytest.skip("romfs/Message not found")
    return p


@pytest.fixture(scope="session")
def corpus_ru_tags(romfs_message):
    """Every distinct group-50 Tag found in any EUru message."""
    from acnhua.formats.msbt import load_archive, raw_to_markup
    from acnhua.tags import Tag, split_markup

    tags = set()
    for path in sorted(romfs_message.glob("*_EUru.sarc.zs")):
        for msbt in load_archive(path).values():
            for raw in msbt.messages:
                tags.update(p for p in split_markup(raw_to_markup(raw))
                            if isinstance(p, Tag) and p.group == 50)
    if not tags:
        pytest.skip("no EUru archives found")
    return sorted(tags, key=lambda t: (t.type, t.params, t.closing))
