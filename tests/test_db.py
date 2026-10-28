import sqlite3

from acnhua.corpus import Entry
from acnhua.db import Selector, StateDB


def _entries():
    return [
        Entry("TalkSNpc", "sza/SP_sza_x", "L1", "Hello", "Привет"),
        Entry("TalkSNpc", "rco/SP_rco_x", "L1", "Hi", "Здравствуй"),
        Entry("LayoutMsg", "Foo", "L2", "", ""),
    ]


def test_upsert_is_idempotent(tmp_path):
    db = StateDB(tmp_path / "state" / "t.db")
    assert db.upsert_entries(_entries()) == 3
    sel = Selector(["LayoutMsg"], ["TalkSNpc/sza/"])
    row = db.next_pending(sel, 10)[0]
    db.save_result(row.id, "done", "x", 1, "m", [], [])
    assert db.upsert_entries(_entries()) == 0
    total = db._con.execute("select count(*) from lines").fetchone()[0]
    assert total == 3
    assert db.counts(sel)["done"] == 1
    db.close()


def test_save_result_survives_reopen(tmp_path):
    p = tmp_path / "t.db"
    db = StateDB(p)
    db.upsert_entries(_entries())
    sel = Selector([], ["TalkSNpc/"])
    row = db.next_pending(sel, 1)[0]
    db.save_result(row.id, "done", "uk-text", 2, "lapa", ["f"], ["t"])
    db.close()
    db2 = StateDB(p)
    assert db2.done_lines("TalkSNpc") == {(row.file, row.label): "uk-text"}
    r = db2._con.execute("select status, attempts, model, flags, terms from lines where id=?", (row.id,)).fetchone()
    assert tuple(r) == ("done", 2, "lapa", '["f"]', '["t"]')
    db2.close()


def test_selector_pilot():
    sel = Selector(["LayoutMsg"], ["TalkSNpc/sza/"])
    assert sel.matches("TalkSNpc", "sza/SP_sza_x")
    assert not sel.matches("TalkSNpc", "rco/SP_rco_x")
    assert sel.matches("LayoutMsg", "anything")


def test_db_uses_wal(tmp_path):
    db = StateDB(tmp_path / "t.db")
    assert db._con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    db.close()


def test_pending_and_status(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries(_entries())
    sel = Selector(["TalkSNpc", "LayoutMsg"], [])
    rows = db.next_pending(sel, 10)
    assert len(rows) == 3
    db.set_status(rows[0].id, "skipped")
    assert len(db.next_pending(sel, 10)) == 2
    assert db.counts(sel)["skipped"] == 1
    assert rows[0].en and rows[0].attempts == 0
    db.close()


def test_requeue(tmp_path):
    import pytest
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries(_entries())
    for i, arch in db._con.execute("select id, archive from lines").fetchall():
        st = "failed" if arch == "TalkSNpc" else "done"
        db.save_result(i, st, "uk", 3, "m", ["f"], ["t"])
    assert db.requeue(Selector(["LayoutMsg"], []), "failed") == 0
    assert db.requeue(Selector([], ["TalkSNpc/sza/"]), "failed") == 1
    r = db._con.execute("select status, uk, attempts, model, flags, terms from lines "
                        "where file='sza/SP_sza_x'").fetchone()
    assert r == ("pending", None, 0, None, None, None)
    assert db.counts(Selector(["TalkSNpc", "LayoutMsg"], [])) == {
        "pending": 1, "done": 1, "failed": 1, "skipped": 0}
    assert db.requeue(Selector(["LayoutMsg"], []), "done") == 1
    with pytest.raises(ValueError):
        db.requeue(Selector(["LayoutMsg"], []), "pending")
    db.close()


def test_next_pending_priority_order(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("A", "f", "1", "a", "а"), Entry("B", "f", "2", "b", "б"),
                       Entry("C", "f", "3", "c", "в")])
    sel = Selector(["A", "B", "C"], [])
    assert [r.archive for r in db.next_pending(sel, 10, priority=["C", "A"])] == ["C", "A", "B"]
    assert [r.archive for r in db.next_pending(sel, 10)] == ["A", "B", "C"]
    db.close()


def test_run_log_lifecycle(tmp_path):
    db = StateDB(tmp_path / "t.db")
    rid = db.start_run("all")
    db.heartbeat_run(rid, 5)
    open_run = db.runs(10)[0]
    assert open_run["id"] == rid and open_run["ended"] is None and open_run["processed"] == 5
    db.end_run(rid, "no pending lines left", 7)
    r = db.runs(10)[0]
    assert r["ended"] and r["reason"] == "no pending lines left" and r["processed"] == 7
    assert r["heartbeat"] >= r["started"]
    db.close()
