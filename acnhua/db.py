"""SQLite translation state (WAL, commit per result)."""
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

# name strings are written from names.tsv and never go to the model
NAMES_ARCHIVE = "String"
NAME_FILES = ("Npc/STR_NNpcName", "Npc/STR_SNpcName")
STATUSES = ("pending", "done", "failed", "skipped")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS lines(
  id INTEGER PRIMARY KEY,
  archive TEXT NOT NULL, file TEXT NOT NULL, label TEXT NOT NULL,
  en TEXT NOT NULL, ru TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  uk TEXT, attempts INTEGER NOT NULL DEFAULT 0, model TEXT,
  flags TEXT, terms TEXT, updated TEXT,
  UNIQUE(archive, file, label)
);
CREATE INDEX IF NOT EXISTS idx_lines_status ON lines(status, archive);
CREATE INDEX IF NOT EXISTS idx_lines_text ON lines(en, ru);
-- the reviewer's verdicts (review.py); kept when a line is requeued: the note goes to the prompt
CREATE TABLE IF NOT EXISTS reviews(
  line INTEGER NOT NULL, round INTEGER NOT NULL,
  uk TEXT NOT NULL, ok INTEGER NOT NULL, note TEXT, updated TEXT,
  PRIMARY KEY(line, round)
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY,
  scope TEXT NOT NULL,
  started TEXT NOT NULL, heartbeat TEXT NOT NULL, ended TEXT,
  reason TEXT, processed INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass
class Row:
    id: int
    archive: str
    file: str
    label: str
    en: str
    ru: str
    status: str
    attempts: int
    review: str = ""      # the reviewer's note on the last translation (prompt hint), if any
    context: str = ""     # scene.scene_context: speaker and neighbouring lines (Talk* only)


@dataclass
class Selector:
    archives: list
    file_prefixes: list

    def matches(self, archive: str, file: str) -> bool:
        return archive in self.archives or any(
            f"{archive}/{file}".startswith(p) for p in self.file_prefixes)

    def sql(self):
        """Return (where_clause, params); empty selector matches nothing."""
        parts, params = [], []
        if self.archives:
            parts.append(f"archive IN ({','.join('?' * len(self.archives))})")
            params += list(self.archives)
        for p in self.file_prefixes:
            parts.append("substr(archive || '/' || file, 1, ?) = ?")
            params += [len(p), p]
        if not parts:
            return "0", []
        return "(" + " OR ".join(parts) + ")", params


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StateDB:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(str(path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=FULL")
        self._con.executescript(_SCHEMA)
        self._con.commit()

    def close(self):
        self._con.close()

    def upsert_entries(self, entries) -> int:
        """Insert new entries as pending; existing rows untouched. Returns number inserted."""
        con = self._con
        before = con.total_changes
        con.executemany(
            "INSERT OR IGNORE INTO lines(archive,file,label,en,ru,status,updated) "
            "VALUES(?,?,?,?,?,'pending',?)",
            ((e.archive, e.file, e.label, e.en, e.ru, _now()) for e in entries))
        con.commit()
        return con.total_changes - before

    def next_pending(self, selector: Selector, limit: int, priority=None) -> list:
        """Pending rows by id (name strings never); archives in `priority` come first, in that order."""
        where, params = selector.sql()
        q = ",".join("?" * len(NAME_FILES))
        where += f" AND NOT (archive=? AND file IN ({q}))"
        params = params + [NAMES_ARCHIVE, *NAME_FILES]
        order, oparams = "id", []
        if priority:
            whens = " ".join("WHEN ? THEN ?" for _ in priority)
            order = f"CASE archive {whens} ELSE ? END, id"
            for i, a in enumerate(priority):
                oparams += [a, i]
            oparams.append(len(priority))
        cur = self._con.execute(
            f"SELECT id,archive,file,label,en,ru,status,attempts FROM lines "
            f"WHERE status='pending' AND {where} ORDER BY {order} LIMIT ?",
            params + oparams + [limit])
        rows = [Row(*r) for r in cur.fetchall()]
        for r in rows:
            r.review = self.review_note(r.id)
        return rows

    def review_note(self, id) -> str:
        """The latest reviewer note on line `id` when it said the translation was wrong."""
        row = self._con.execute(
            "SELECT uk, note, round FROM reviews WHERE line=? ORDER BY round DESC LIMIT 1",
            (id,)).fetchone()
        if row is None or row[1] is None:
            return ""
        if not row[0] or row[2] > 0:
            # a reviewer's verdict: the note alone; shown the rejected translation the model
            # kept most of it (675 of 1011 lines still had the very word the note named)
            return row[1]
        return f"попередній переклад «{row[0]}» — {row[1]}"   # tags check: the text may stay

    def save_result(self, id, status, uk, attempts, model, flags, terms):
        with self._con:
            self._con.execute(
                "UPDATE lines SET status=?, uk=?, attempts=?, model=?, flags=?, terms=?, updated=? "
                "WHERE id=?",
                (status, uk, attempts, model, json.dumps(list(flags), ensure_ascii=False),
                 json.dumps(list(terms), ensure_ascii=False), _now(), id))

    def copy_to_twins(self, id) -> int:
        """Give pending rows with the same EN and RU (name strings never) the result of row `id`;
        the same line is translated once and reads the same everywhere. Returns rows changed."""
        q = ",".join("?" * len(NAME_FILES))
        with self._con:
            cur = self._con.execute(
                f"UPDATE lines SET (status, uk, attempts, model, flags, terms, updated) = "
                f"(SELECT status, uk, attempts, model, flags, terms, updated FROM lines WHERE id=?) "
                f"WHERE status='pending' AND id<>? "
                f"AND (en, ru) = (SELECT en, ru FROM lines WHERE id=?) "
                f"AND NOT (archive=? AND file IN ({q}))",
                [id, id, id, NAMES_ARCHIVE, *NAME_FILES])
        return cur.rowcount

    def scene_lines(self, id, archive, file, before: int, after: int) -> tuple:
        """Lines of the same file around row `id`: ([(en, uk or None)] before it, oldest first,
        [en] after it); uk only for done lines."""
        prev = self._con.execute(
            "SELECT en, CASE WHEN status='done' THEN uk END FROM lines "
            "WHERE archive=? AND file=? AND id<? ORDER BY id DESC LIMIT ?",
            (archive, file, id, before)).fetchall()
        nxt = self._con.execute(
            "SELECT en FROM lines WHERE archive=? AND file=? AND id>? ORDER BY id LIMIT ?",
            (archive, file, id, after)).fetchall()
        return [tuple(r) for r in reversed(prev)], [r[0] for r in nxt]

    def is_pending(self, id) -> bool:
        row = self._con.execute("SELECT status FROM lines WHERE id=?", (id,)).fetchone()
        return row is not None and row[0] == "pending"

    def has_translation(self, id) -> bool:
        row = self._con.execute("SELECT uk FROM lines WHERE id=?", (id,)).fetchone()
        return row is not None and bool(row[0])

    def set_status(self, id, status):
        with self._con:
            self._con.execute("UPDATE lines SET status=?, updated=? WHERE id=?", (status, _now(), id))

    def requeue(self, selector: Selector, status: str) -> int:
        """Set `status` rows of `selector` back to pending (uk/attempts/model/flags/terms cleared).
        Returns the number of rows changed."""
        if status not in ("failed", "done"):
            raise ValueError(f"cannot requeue status {status!r}")
        where, params = selector.sql()
        with self._con:
            cur = self._con.execute(
                f"UPDATE lines SET status='pending', uk=NULL, attempts=0, model=NULL, flags=NULL, "
                f"terms=NULL, updated=? WHERE status=? AND {where}", [_now(), status] + params)
        return cur.rowcount

    def counts(self, selector: Selector) -> dict:
        where, params = selector.sql()
        out = {s: 0 for s in STATUSES}
        for st, n in self._con.execute(
                f"SELECT status, COUNT(*) FROM lines WHERE {where} GROUP BY status", params):
            out[st] = n
        return out

    def start_run(self, scope: str) -> int:
        with self._con:
            now = _now()
            cur = self._con.execute("INSERT INTO runs(scope,started,heartbeat) VALUES(?,?,?)",
                                    (scope, now, now))
        return cur.lastrowid

    def heartbeat_run(self, id, processed: int):
        """A run whose heartbeat stops without `ended` was cut off (power loss, closed window)."""
        with self._con:
            self._con.execute("UPDATE runs SET heartbeat=?, processed=? WHERE id=?",
                              (_now(), processed, id))

    def end_run(self, id, reason: str, processed: int):
        with self._con:
            now = _now()
            self._con.execute(
                "UPDATE runs SET heartbeat=?, ended=?, reason=?, processed=? WHERE id=?",
                (now, now, reason, processed, id))

    def runs(self, limit: int) -> list:
        """Newest first, as dicts."""
        cur = self._con.execute(
            "SELECT id,scope,started,heartbeat,ended,reason,processed FROM runs "
            "ORDER BY id DESC LIMIT ?", (limit,))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def done_lines(self, archive: str) -> dict:
        cur = self._con.execute(
            "SELECT file,label,uk FROM lines WHERE archive=? AND status='done'", (archive,))
        return {(f, l): uk for f, l, uk in cur}
