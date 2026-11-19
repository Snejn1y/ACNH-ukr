"""Retry passes over finished lines, keeping what they have unless the retry does better.

`tags`: done lines whose tags were placed by position (`tags_auto_placed`): many landed in the
wrong word (names cut in two, colour spans shifted). They go back with an automatic note
(reviews round 0), so they take the reviewed-line path: EN or RU markup template, never tags
by position. A retry that fails leaves the old translation in place (translate.run).
`failed`: lines no attempt could translate; set `secondary` in config.toml for this pass.
"""
import json

from .checks import visible_text
from .db import StateDB, _now

TAGS_ROUND = 0      # reviews round of the automatic tag check; real review rounds start at 1
TAGS_NOTE = ("маркери тегів стояли не біля тих слів, що в EN (розірване ім'я, зсунутий колір): "
             "текст можна лишити, але кожен маркер має стояти біля того самого слова, що й в EN")


def requeue_tags(db_path) -> int:
    """Set the done lines with tags placed by position back to pending, translation kept."""
    db = StateDB(db_path)
    try:
        rows = [(id_, uk) for id_, uk, flags in db._con.execute(
            "SELECT id, uk, flags FROM lines WHERE status='done' AND uk IS NOT NULL "
            "AND flags LIKE '%tags_auto_placed%'") if "tags_auto_placed" in json.loads(flags)]
        with db._con:
            for id_, uk in rows:
                db._con.execute(
                    "INSERT OR REPLACE INTO reviews(line, round, uk, ok, note, updated) "
                    "VALUES(?,?,?,0,?,?)", (id_, TAGS_ROUND, visible_text(uk), TAGS_NOTE, _now()))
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
