"""Retry passes over finished lines, keeping what they have unless the retry does better.

`tags`: done lines whose tags were placed by position (`tags_auto_placed`): many landed in the
wrong word (names cut in two, colour spans shifted). They go back with an automatic note
(reviews round 0), so they take the reviewed-line path: EN or RU markup template, never tags
by position. A retry that fails leaves the old translation in place (translate.run).
`failed`: lines no attempt could translate; set `secondary` in config.toml for this pass.
"""
import json
import re

from .checks import visible_text
from .db import StateDB, _now
from .tags import Tag, split_markup

TAGS_ROUND = 0      # reviews round of the automatic tag check; real review rounds start at 1
TAGS_NOTE = ("маркери тегів стояли не біля тих слів, що в EN (розірване ім'я, зсунутий колір): "
             "текст можна лишити, але кожен маркер має стояти біля того самого слова, що й в EN")


GLUED_NOTE = ("вставка (ім'я, предмет чи число) опинилася посеред слова: її маркер має стояти "
              "окремим словом, як в EN")
EMPTY_NOTE = ("кольорове виділення вийшло порожнім: слово, яке в EN виділене кольором, має стояти "
              "між маркерами кольору")
# tags whose place matters to the reader: inserted words (names, items, numbers)
_INSERTS = {(110, None), (115, None), (125, None), (50, 3), (50, 23), (60, 11)}
_LETTER = re.compile(r"[^\W\d_]")


def _insert(t) -> bool:
    return (t.group, None) in _INSERTS or (t.group, t.type) in _INSERTS


def _colour_open(t) -> bool:
    return t.group == 0 and t.type == 3 and t.params != "ffff"


def tag_problems(markup: str) -> set:
    """"glued": an inserted word inside a word; "empty": a colour span with nothing in it."""
    parts, out = split_markup(markup), set()
    for k, p in enumerate(parts):
        if not isinstance(p, Tag):
            continue
        prev = parts[k - 1] if k and isinstance(parts[k - 1], str) else ""
        nxt = parts[k + 1] if k + 1 < len(parts) and isinstance(parts[k + 1], str) else ""
        if _insert(p) and _LETTER.match(prev[-1:] or "0") and _LETTER.match(nxt[:1] or "0"):
            out.add("glued")
        after = parts[k + 1] if k + 1 < len(parts) else None
        if _colour_open(p) and isinstance(after, Tag) and after.group == 0 and after.type == 3:
            out.add("empty")
    return out


def fix_colour_space(markup: str) -> str:
    """Move the spaces a colour span starts with in front of it ("{c} word" -> " {c}word")."""
    parts = list(split_markup(markup))
    out = []
    for k, p in enumerate(parts):
        nxt = parts[k + 1] if k + 1 < len(parts) else None
        if isinstance(p, Tag) and _colour_open(p) and isinstance(nxt, str) and nxt.strip() \
                and nxt[:1].isspace():
            lead = nxt[:len(nxt) - len(nxt.lstrip())]
            out.append(lead)
            parts[k + 1] = nxt[len(lead):]
        out.append(str(p))
    return "".join(out)


def _requeue(db, rows) -> None:
    """rows: (id, uk, note); each goes back to pending with its translation and the note."""
    with db._con:
        for id_, uk, note in rows:
            db._con.execute(
                "INSERT OR REPLACE INTO reviews(line, round, uk, ok, note, updated) "
                "VALUES(?,?,?,0,?,?)", (id_, TAGS_ROUND, visible_text(uk), note, _now()))
            db._con.execute("UPDATE lines SET status='pending', attempts=0 WHERE id=?", (id_,))


def requeue_tags(db_path) -> int:
    """Set the done lines with tags placed by position back to pending, translation kept."""
    db = StateDB(db_path)
    try:
        rows = [(id_, uk, TAGS_NOTE) for id_, uk, flags in db._con.execute(
            "SELECT id, uk, flags FROM lines WHERE status='done' AND uk IS NOT NULL "
            "AND flags LIKE '%tags_auto_placed%'") if "tags_auto_placed" in json.loads(flags)]
        _requeue(db, rows)
        return len(rows)
    finally:
        db.close()


def requeue_broken(db_path) -> tuple:
    """Fix colour spans that start with a space in place; send lines with an inserted word glued
    into a word or an empty colour span (and RU without the same fault) back to the queue.
    Returns (fixed, requeued)."""
    db = StateDB(db_path)
    try:
        fixed, rows = [], []
        for id_, ru, uk in db._con.execute(
                "SELECT id, ru, uk FROM lines WHERE status='done' AND uk IS NOT NULL "
                "AND model NOT IN ('glossary', 'owner')"):
            new = fix_colour_space(uk)
            if new != uk and fix_colour_space(ru) == ru:
                fixed.append((new, _now(), id_))
                uk = new
            bad = tag_problems(uk) - tag_problems(ru)
            if bad:
                note = "; ".join(n for k, n in (("glued", GLUED_NOTE), ("empty", EMPTY_NOTE))
                                 if k in bad)
                rows.append((id_, uk, note))
        with db._con:
            db._con.executemany("UPDATE lines SET uk=?, updated=? WHERE id=?", fixed)
        _requeue(db, rows)
        return len(fixed), len(rows)
    finally:
        db.close()


STAND_IN_NOTE = ("у попередніх спробах замість маркерів у відповіді були <…>-підказки з EN: "
                 "на місці кожної вставки став її маркер [[n]] з RU")


def requeue_stand_ins(db_path) -> int:
    """Failed lines whose answers kept EN stand-ins instead of markers: back to the queue with a
    note, markup mode only (a plain answer would get its tags placed by position)."""
    from .checks import en_extras
    db = StateDB(db_path)
    try:
        rows = [(id_, "", STAND_IN_NOTE) for id_, en, ru, flags in db._con.execute(
            "SELECT id, en, ru, flags FROM lines WHERE status IN ('failed', 'pending') "
            "AND archive<>'String'")
            if "stand_in" in (flags or "") or en_extras(en, ru)]
        with db._con:
            for id_, _, note in rows:
                db._con.execute(
                    "INSERT OR REPLACE INTO reviews(line, round, uk, ok, note, updated) "
                    "VALUES(?,?,'',0,?,?)", (id_, TAGS_ROUND, note, _now()))
                db._con.execute("UPDATE lines SET status='pending', attempts=0 WHERE id=?", (id_,))
        return len(rows)
    finally:
        db.close()


def requeue_failed(db_path) -> int:
    """Set the failed lines back to pending."""
    db = StateDB(db_path)
    try:
        with db._con:
            return db._con.execute(
                "UPDATE lines SET status='pending', attempts=0 WHERE status='failed'").rowcount
    finally:
        db.close()
