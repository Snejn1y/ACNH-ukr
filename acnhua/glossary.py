"""Glossary: `EN = UA` lines, `#` comments."""
import re
from pathlib import Path


def load_glossary(path) -> dict:
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        en, ua = line.split("=", 1)
        en, ua = en.strip(), ua.strip()
        if en and ua:
            out[en] = ua
    return out


def terms_in(en: str, glossary: dict) -> dict:
    """Glossary terms found in `en` (word bounds, case-insensitive); longer terms win."""
    found = {}
    taken = []  # spans already covered by longer terms
    for term in sorted(glossary, key=len, reverse=True):
        pat = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.I)
        hit = False
        for m in pat.finditer(en):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            hit = True
        if hit:
            found[term] = glossary[term]
    return found
