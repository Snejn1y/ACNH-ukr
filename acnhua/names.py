"""names.tsv: the character-name glossary (EN is truth, RU is raw material) and its name strings."""
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .db import StateDB
from .glossary import load_glossary
from .names_markup import (
    _is_table, base_from, build_name_markup, fallback_forms, gender_from_ru, ru_case_forms,
    ru_follows_en, ru_nominative, ru_to_uk)
from .tags import decode_variants, split_markup

NAME_FILES = ("Npc/STR_NNpcName", "Npc/STR_SNpcName")
SPECIAL_FILE = "Npc/STR_SNpcName"
NAMES_ARCHIVE = "String"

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


def load_names(path) -> list:
    path = Path(path)
    if not path.exists():
        return []
    text = path.read_bytes().decode("utf-8-sig")
    out = []
    for i, line in enumerate(text.splitlines()):
        if i == 0 or not line.strip():
            continue
        c = line.split("\t")
        c += [""] * (len(_COLUMNS) - len(c))
        out.append(NameEntry(c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], _forms_parse(c[8]),
                             c[9] or "fallback", c[10], c[11].strip() == "1", c[12]))
    return out


def save_names(path, entries) -> None:
    path = Path(path)
    lines = ["\t".join(_COLUMNS)]
    for e in entries:
        lines.append("\t".join(_clean(v) for v in (
            e.key, e.en, e.ru, e.base, e.pun, e.pun_reason, e.chosen, e.source,
            _forms_text(e.forms), e.forms_by, e.gender, "1" if e.reviewed else "0", e.attention)))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    os.replace(tmp, path)


# --- case tables aligned to the words of a name ---

def _word_positions(ru_markup: str, chosen: str) -> list:
    """Per RU case table, the index of the chosen word it lands on (counted from the end)."""
    seen, idx = "", []
    for part in split_markup(ru_markup):
        if isinstance(part, str):
            seen += part
        elif _is_table(part):
            idx.append(len(seen.split()) - 1)
            seen += decode_variants(part)[1][0]
    n_ru, n = len(ru_nominative(ru_markup).split()), len(chosen.split(" "))
    return [n - (n_ru - i) if i >= 0 and n - (n_ru - i) >= 0 else None for i in idx]


def _fallback_groups(ru: str, chosen: str) -> list:
    words = chosen.split(" ")
    gender = gender_from_ru(ru)
    out = []
    for pos, ru_forms in zip(_word_positions(ru, chosen), ru_case_forms(ru)):
        out.append(fallback_forms(words[pos], gender, [ru_to_uk(f) for f in ru_forms])
                   if pos is not None else [])
    return out


def _case_names(e: NameEntry) -> list:
    """Full names in nom, acc, dat, gen; just [chosen] when the forms do not fit."""
    pos = _word_positions(e.ru, e.chosen) if e.ru else []
    if not pos or len(pos) != len(e.forms) or None in pos or any(len(g) != 4 for g in e.forms):
        return [e.chosen]
    words = e.chosen.split(" ")
    out = []
    for k in range(4):
        w = list(words)
        for p, g in zip(pos, e.forms):
            w[p] = g[k]
        out.append(" ".join(w))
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
    """Write every entry into its name string. Returns (done, failed); no row stays pending."""
    done = failed = 0
    db = StateDB(db_path)
    try:
        for e in entries:
            row = db._con.execute("SELECT id,ru FROM lines WHERE archive=? AND file=? AND label=?",
                                  (NAMES_ARCHIVE, e.file, e.label)).fetchone()
            if row is None:
                continue
            try:
                if not e.chosen.strip():
                    raise ValueError("no name chosen yet")
                markup = build_name_markup(row[1], e.chosen, e.forms)
            except ValueError as ex:
                db.save_result(row[0], "failed", None, 0, "glossary", [f"name_build:{ex}"], [])
                failed += 1
                continue
            db.save_result(row[0], "done", markup, 0, "glossary", [], [])
            done += 1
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


def missing_special_names(en_visible: str, uk_visible: str, entries) -> list:
    special = [e for e in entries if e.file == SPECIAL_FILE]
    return [e.en for e in _find(en_visible, special)
            if not any(f in uk_visible for f in _case_names(e) + [e.chosen])]
