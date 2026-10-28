from acnhua.corpus import Entry
from acnhua.dashboard import render, write_dashboard
from acnhua.db import StateDB


def _db(tmp_path):
    p = tmp_path / "state" / "t.db"
    db = StateDB(p)
    db.upsert_entries([Entry("String", "f", "1", "Apple", "Яблоко"),
                       Entry("String", "f", "2", "<b>Pear</b>", "Груша"),
                       Entry("Mail", "m", "3", "Hi", "Привет"),
                       Entry("Mail", "m", "4", "Yo", "Йо")])
    ids = [r[0] for r in db._con.execute("select id from lines order by id")]
    db.save_result(ids[0], "done", "Яблуко", 1, "lapa-iq4", ["too_long"], [])
    db.save_result(ids[1], "failed", None, 5, "lapa", ["last_error:tags <x>"], [])
    rid = db.start_run("all")
    db.heartbeat_run(rid, 2)
    db.close()
    return p


def test_render_shows_progress_lines_and_runs(tmp_path):
    html = render(_db(tmp_path))
    assert "<title>" in html and 'http-equiv="refresh"' in html
    assert "String" in html and "Mail" in html
    assert "Яблуко" in html and "Apple" in html            # recent done line
    assert "&lt;b&gt;Pear&lt;/b&gt;" in html                 # failed line, escaped
    assert "<b>Pear</b>" not in html
    assert "last_error:tags &lt;x&gt;" in html
    assert "too_long" in html                                # flag counts
    assert "data-heartbeat=" in html                         # client-side staleness check


def test_render_empty_db(tmp_path):
    p = tmp_path / "t.db"
    StateDB(p).close()
    assert "<title>" in render(p)


def test_write_dashboard_atomic(tmp_path):
    p = _db(tmp_path)
    out = write_dashboard(p)
    assert out == p.parent / "dashboard.html"
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert not list(p.parent.glob("*.tmp"))
