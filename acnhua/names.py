"""names.tsv: the character-name glossary (EN is truth, RU is raw material) and its name strings."""
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .db import NAME_FILES, NAMES_ARCHIVE, StateDB
from .glossary import load_glossary
from .names_markup import (
    base_from, build_name_markup, fallback_forms, gender_from_ru, ru_case_forms,
    ru_follows_en, ru_nominative, ru_to_uk, table_units)

NAMES_FILE = "names.tsv"
SPECIAL_FILE = "Npc/STR_SNpcName"

_COLUMNS = ("key", "en", "ru", "base", "pun", "pun_reason", "chosen", "source", "forms",
            "forms_by", "gender", "reviewed", "attention")


@dataclass
class NameEntry:
    key: str
    en: str
    ru: str
    base: str
    pun: str
    pun_reason: str
    chosen: str
    source: str
    forms: list
    forms_by: str
    gender: str
    reviewed: bool
    attention: str

    @property
    def file(self) -> str:
        return self.key.split("|", 1)[0]

    @property
    def label(self) -> str:
        return self.key.split("|", 1)[1]


def _clean(v: str) -> str:
    return re.sub(r"[\t\r\n]", " ", v)


def _forms_text(forms) -> str:
    return " ; ".join("|".join(_clean(f) for f in g) for g in forms)


def _forms_parse(text: str) -> list:
    return [g.strip().split("|") for g in text.split(" ; ")] if text.strip() else []


def replace_file(tmp: Path, path: Path, tries: int = 20, wait: float = 0.1) -> None:
    """os.replace that waits out a moment when another program is reading the file (Windows
    refuses to replace a file that is open: the page, Excel, an editor, a progress check)."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait)


class NamesFileError(ValueError):
    """names.tsv cannot be decoded: it was saved in an encoding the loader does not know."""


def _decode(data: bytes) -> str:
    """UTF-8 (BOM or not), UTF-16 with a BOM (Excel "Unicode text"), else cp1251 (Excel ANSI).

    The decoded text must start with our header row; anything else is a wrong encoding."""
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    for enc in ("utf-16",) if utf16 else ("utf-8-sig", "cp1251"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        head = text.split("\t", 1)[0].strip().lstrip("﻿")   # Notepad may add a 2nd BOM
        if not text.strip() or _unquote(head) == _COLUMNS[0]:
            return text
    raise NamesFileError("names.tsv: wrong file encoding; save it as UTF-8")


def _unquote(v: str) -> str:
    """Undo Excel's CSV quoting of a field: wrapped in quotes, inner quotes doubled."""
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1].replace('""', '"')
    return v


def _quote(v: str) -> str:
    """The one value _unquote would change: wrap it the way Excel does."""
    return '"' + v.replace('"', '""') + '"' if len(v) >= 2 and v[0] == v[-1] == '"' else v


def load_names(path) -> list:
    path = Path(path)
    if not path.exists():
        return []
    text = _decode(path.read_bytes())
    out = []
    for i, line in enumerate(text.splitlines()):
        if i == 0 or not line.strip():
            continue
        c = [_unquote(v) for v in line.split("\t")]
        c += [""] * (len(_COLUMNS) - len(c))
        out.append(NameEntry(c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], _forms_parse(c[8]),
                             c[9] or "fallback", c[10], c[11].strip() == "1", c[12]))
    return out


def save_names(path, entries) -> None:
    path = Path(path)
    lines = ["\t".join(_COLUMNS)]
    for e in entries:
        lines.append("\t".join(_quote(_clean(v)) for v in (
            e.key, e.en, e.ru, e.base, e.pun, e.pun_reason, e.chosen, e.source,
            _forms_text(e.forms), e.forms_by, e.gender, "1" if e.reviewed else "0", e.attention)))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(("\n".join(lines) + "\n").encode("utf-8-sig"))   # the BOM tells Excel: UTF-8
    replace_file(tmp, path)


# --- case tables aligned to the words of a name ---

def _fallback_groups(ru: str, chosen: str) -> list:
    gender = gender_from_ru(ru)
    out = []
    for span, ru_forms in zip(table_units(ru, chosen), ru_case_forms(ru)):
        out.append(fallback_forms(chosen[span[0]:span[1]], gender,
                                  [ru_to_uk(f) for f in ru_forms]) if span else [])
    return out


def _case_names(e: NameEntry) -> list:
    """Full names in nom, acc, dat, gen; just [chosen] when the forms do not fit."""
    spans = table_units(e.ru, e.chosen) if e.ru else []
    if not spans or len(spans) != len(e.forms) or None in spans \
            or any(len(g) != 4 for g in e.forms):
        return [e.chosen]
    out = []
    for k in range(4):
        name = e.chosen
        for (a, b), g in sorted(zip(spans, e.forms), reverse=True):
            name = name[:a] + g[k] + name[b:]
        out.append(name)
    return out


# --- init / apply ---

def _name_rows(db: StateDB) -> list:
    q = ",".join("?" * len(NAME_FILES))
    return db._con.execute(
        f"SELECT file,label,en,ru FROM lines WHERE archive=? AND file IN ({q}) ORDER BY id",
        [NAMES_ARCHIVE, *NAME_FILES]).fetchall()


def _new_entry(file, label, en, ru, seeded) -> NameEntry:
    base, attention = "", ""
    if ru_follows_en(en, ru_nominative(ru)):
        base = base_from(en, ru)
    else:
        attention = f"ru_renamed: {ru_nominative(ru)}"
    chosen, source = (seeded, "glossary") if seeded else (base, "base")
    if seeded:
        attention = ""
    return NameEntry(f"{file}|{label}", en, ru, base, "", "", chosen, source,
                     _fallback_groups(ru, chosen) if chosen else [], "fallback",
                     gender_from_ru(ru), False, attention)


def _strip_glossary_lines(path: Path, keys: set) -> None:
    """Drop the `EN = UA` lines of `keys`; every other byte stays."""
    keep = []
    for line in path.read_bytes().splitlines(keepends=True):
        text = line.decode("utf-8-sig").strip()
        if text and not text.startswith("#") and "=" in text \
                and text.split("=", 1)[0].strip() in keys:
            continue
        keep.append(line)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(b"".join(keep))
    os.replace(tmp, path)


def init_names(db_path, names_path, glossary_path) -> tuple:
    """Add an entry per name row not in names.tsv yet. Returns (added, seeded from glossary)."""
    entries = load_names(names_path)
    have = {e.key for e in entries}
    glossary = load_glossary(glossary_path) if Path(glossary_path).exists() else {}
    db = StateDB(db_path)
    try:
        rows = _name_rows(db)
    finally:
        db.close()
    added, seeded = 0, set()
    for file, label, en, ru in rows:
        if f"{file}|{label}" in have:
            continue
        e = _new_entry(file, label, en, ru, glossary.get(en, ""))
        entries.append(e)
        added += 1
        if e.source == "glossary":
            seeded.add(e.key)
    if added:
        save_names(names_path, entries)
    if seeded:
        _strip_glossary_lines(Path(glossary_path), {e.en for e in entries if e.key in seeded})
    return added, len(seeded)


def apply_names(db_path, entries) -> tuple:
    """Write every entry into its name string. Returns (done, failed); no row stays pending.

    A row whose status, text and failure reason are already what they would become is not
    written (its `updated` time stays)."""
    done = failed = 0
    db = StateDB(db_path)
    try:
        for e in entries:
            row = db._con.execute(
                "SELECT id,ru,status,uk,flags FROM lines WHERE archive=? AND file=? AND label=?",
                (NAMES_ARCHIVE, e.file, e.label)).fetchone()
            if row is None:
                continue
            try:
                if not e.chosen.strip():
                    raise ValueError("no name chosen yet")
                status, uk, flags = "done", build_name_markup(row[1], e.chosen, e.forms), []
                done += 1
            except ValueError as ex:
                status, uk, flags = "failed", None, [f"name_build:{ex}"]
                failed += 1
            if (row[2], row[3], json.loads(row[4] or "[]")) != (status, uk, flags):
                db.save_result(row[0], status, uk, 0, "glossary", flags, [])
    finally:
        db.close()
    return done, failed


# --- using the entries on text ---

def _find(en_visible: str, entries) -> list:
    """Entries whose EN name occurs as whole words; longest first, overlapped shorter ones dropped."""
    out, taken = [], []
    for e in sorted((e for e in entries if e.en and e.chosen), key=lambda e: len(e.en), reverse=True):
        if any(x.en == e.en for x in out):
            continue
        hits = [m.span() for m in re.finditer(r"(?<!\w)" + re.escape(e.en) + r"(?!\w)", en_visible)]
        hits = [h for h in hits if not any(h[0] < b and a < h[1] for a, b in taken)]
        if hits:
            taken += hits
            out.append(e)
    return out


def prompt_names(en_visible: str, entries) -> dict:
    out = {}
    for e in _find(en_visible, entries):
        c = _case_names(e)
        out[e.en] = e.chosen if len(c) < 4 else \
            f"{e.chosen} (знах. {c[1]}, дав. {c[2]}, род. {c[3]})"
    return out


def _spans(term: str, text: str, flags=0) -> list:
    return [m.span() for m in re.finditer(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, flags)]


def missing_special_names(en_visible: str, uk_visible: str, entries, terms=()) -> list:
    """Special characters named in EN but in none of their forms in UK.

    A name whose every EN occurrence lies inside a glossary term (`terms`, e.g. K.K. inside
    "K.K. Slider") is the term's business, not checked here."""
    inside = [s for t in terms for s in _spans(t, en_visible, re.I)]
    special = [e for e in entries if e.file == SPECIAL_FILE]
    return [e.en for e in _find(en_visible, special)
            if any(not any(a <= h0 and h1 <= b for a, b in inside)
                   for h0, h1 in _spans(e.en, en_visible))
            and not any(f in uk_visible for f in _case_names(e) + [e.chosen])]
