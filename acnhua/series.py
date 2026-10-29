"""Series glossary: words shared by many item names ("ironwood", "imperial", "Bunny Day").

Each item name is translated on its own, so a series word came out differently every time.
`series.tsv` (repo root, the owner's work) fixes one Ukrainian rendering per series word; the
local model proposes it, the owner reviews it on the glossary page, and translation passes it to
the model like a glossary.txt term, for name strings (archive String) only.
"""
import re
from dataclasses import dataclass
from pathlib import Path

from .checks import hard_errors, visible_text
from .db import StateDB
from .names import replace_file

SERIES_FILE = "series.tsv"
SERIES_ARCHIVE = "String"     # series terms are used for the name strings of this archive only
_COLUMNS = ("term", "count", "examples", "ru", "proposal", "chosen", "use", "reviewed")
MIN_NAMES = 3
MAX_WORDS = 3
MAX_LEN = 40
NAME_FILES = ("Item/", "Outfit/", "STR_House", "STR_Wherearen")
# words the model renders the same way anyway; forcing a term on them would only hurt
_COMMON = set("""
white black red blue green yellow pink purple orange brown gray grey beige navy aqua light dark
pale cream lime olive silver ivory teal mint
small medium large big tall low long short mini giant tiny huge round square
simple plain basic old new no top super custom common fancy""".split())
_LINKS = {"&", "and", "of", "the", "a", "with", "in", "on"}

SERIES_SYSTEM = """Ти — професійний локалізатор відеогри Animal Crossing: New Horizons українською мовою.

Завдання: у кількох англійських назвах предметів повторюється спільна частина — назва серії, матеріал, стиль, бренд чи свято. Скажи, як писати цю частину українською, щоб вона була однакова в усіх цих назвах.
- Зміст бери з англійських назв. Російські назви — лише підказка змісту: не копіюй російських слів.
- Відповідь — лише українська частина назви: прикметник (чоловічий рід, називний відмінок) або незмінна фраза («із …», «у стилі …», «на …»). Бренди й назви латиницею лишай латиницею.
- Без пояснень, без лапок, без слова «Частина».

Приклади (вигадані слова, не з гри):
Частина: frostfern → із морозної папороті
Частина: sparkly → блискучий
Частина: Moonfest → на Місячне свято
Частина: Zibzab Co. → Zibzab Co.
Частина: oakstone → дубово-кам'яний"""


@dataclass
class SeriesEntry:
    term: str          # lower case, as matched in EN (case-insensitive)
    count: int         # item names that contain it
    examples: str      # a few of those names, "; "
    ru: str            # their RU names, "; " (context only)
    proposal: str      # the model's rendering
    chosen: str        # what translation uses ("" = nothing yet)
    use: bool          # False: the owner decided the model should handle the word freely
    reviewed: bool


def _common(word: str) -> bool:
    return word in _COMMON or word.split("-")[0] in _COMMON


def candidates(db_path) -> list:
    """Series words of the item names in the state DB, most frequent first."""
    db = StateDB(db_path)
    try:
        rows = db._con.execute(
            "SELECT en, ru FROM lines WHERE archive='String' AND ("
            + " OR ".join("file LIKE ?" for _ in NAME_FILES) + ")",
            [f + "%" for f in NAME_FILES]).fetchall()
    finally:
        db.close()
    names = {}
    for en, ru in rows:
        t = " ".join(visible_text(en).split())
        if t:
            names.setdefault(t.lower(), (t, " ".join(visible_text(ru).split())))
    hits = {}
    for low in names:
        ws = low.split()
        for n in range(1, min(MAX_WORDS, len(ws) - 1) + 1):
            p = " ".join(ws[:n])
            if ws[n - 1] in _LINKS or _common(ws[0]):
                continue
            hits.setdefault(p, []).append(low)
    kept = {p: sorted(v) for p, v in hits.items() if len(v) >= MIN_NAMES}
    out = []
    for p, v in kept.items():
        # a longer prefix that covers most of these names ("glimmer moss" over "glimmer") wins
        if any(q.startswith(p + " ") and len(kept[q]) >= max(MIN_NAMES, 0.6 * len(v))
               for q in kept):
            continue
        ex = v[:3]
        out.append(SeriesEntry(p, len(v), "; ".join(names[x][0] for x in ex),
                               "; ".join(names[x][1] for x in ex), "", "", True, False))
    return sorted(out, key=lambda e: (-e.count, e.term))


def _clean(v: str) -> str:
    return " ".join(str(v).replace("\t", " ").split())


def save_series(path, entries) -> None:
    path = Path(path)
    lines = ["\t".join(_COLUMNS)]
    for e in entries:
        lines.append("\t".join(_clean(v) for v in (
            e.term, e.count, e.examples, e.ru, e.proposal, e.chosen,
            "1" if e.use else "0", "1" if e.reviewed else "0")))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(("\n".join(lines) + "\n").encode("utf-8-sig"))
    replace_file(tmp, path)


def load_series(path) -> list:
    path = Path(path)
    if not path.exists():
        return []
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines()):
        if i == 0 or not line.strip():
            continue
        c = line.split("\t") + [""] * len(_COLUMNS)
        out.append(SeriesEntry(c[0], int(c[1] or 0), c[2], c[3], c[4], c[5],
                               c[6].strip() != "0", c[7].strip() == "1"))
    return out


def init_series(db_path, path, exclude=frozenset()) -> int:
    """Add new candidates to series.tsv (existing entries are the owner's: kept); `exclude`:
    lower-case terms to leave out (character names: names.tsv has them). Returns added."""
    have = load_series(path)
    known = {e.term for e in have} | set(exclude)
    new = [c for c in candidates(db_path) if c.term not in known]
    save_series(path, have + new)
    return len(new)


def _ok(text: str) -> bool:
    """A rendering the owner may type: letters, no Russian-only ones, no markup, short."""
    return (0 < len(text) <= MAX_LEN and re.search(r"[^\W\d_]", text) is not None
            and not hard_errors(text, "", None) and not any(c in text for c in "|{}[]\n→"))


def _model_ok(answer: str, term: str) -> bool:
    """The model's answer: Ukrainian, or the term itself kept (a brand in Latin letters)."""
    return _ok(answer) and "Частина" not in answer and (
        re.search(r"[а-яіїєґ]", answer, re.I) is not None or answer.lower() == term.lower())


def propose_series(cfg, path, llm=None) -> int:
    """Ask the model for every entry without a proposal; saves after each answer. Returns how
    many entries still have nothing chosen."""
    if llm is None:
        from .names_propose import one_line_chat   # here: names_propose imports translate
        llm = one_line_chat
    o = cfg.ollama
    for e in load_series(path):
        if e.proposal or e.chosen or not e.use:
            continue
        user = (f"Назви з цією частиною: {e.examples}\n"
                f"Російські назви (лише підказка): {e.ru}\nЧастина: {e.term} →")
        answer = (llm(o.url, o.primary, SERIES_SYSTEM, user, 0.2, o.timeout) or "").strip()
        answer = answer.splitlines()[0].split("→")[-1].strip(" «»\"'") if answer else ""
        if not _model_ok(answer, e.term):
            print(f"[series] {e.term}: no usable answer ({answer[:40]!r})", flush=True)
            continue
        entries = load_series(path)                  # the page may have changed others
        for d in entries:
            if d.term == e.term and not d.chosen:
                d.proposal = d.chosen = answer
        save_series(path, entries)
    return sum(1 for e in load_series(path) if e.use and not e.chosen)


def series_glossary(path=SERIES_FILE) -> dict:
    """{term: Ukrainian} for translation: entries in use with a chosen rendering."""
    return {e.term: e.chosen for e in load_series(path) if e.use and e.chosen}
