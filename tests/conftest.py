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
