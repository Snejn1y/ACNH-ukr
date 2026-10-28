import io

from acnhua.__main__ import main, safe_console
from acnhua.corpus import Entry
from acnhua.db import Selector, StateDB


def _config(tmp_path):
    db = tmp_path / "state" / "t.db"
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        "[paths]\n"
        f"romfs_message = '{(tmp_path / 'romfs').as_posix()}'\n"
        f"db = '{db.as_posix()}'\n"
        f"mod_out = '{(tmp_path / 'mod').as_posix()}'\n"
        "glossary = 'g.txt'\noverrides = 'o.tsv'\nrusisms = 'r.txt'\n"
        "[ollama]\nurl = 'http://127.0.0.1:1/v1'\ntimeout = 5\nprimary = 'a'\nsecondary = 'b'\n"
        "temperatures = [0.2]\n"
        "[pilot]\narchives = ['A']\nfile_prefixes = ['B/x/']\n", encoding="utf-8")
    s = StateDB(db)
    s.upsert_entries([Entry("A", "f", "1", "Hi", "Привет"), Entry("A", "f", "2", "Yo", "Йо"),
                      Entry("B", "x/f", "3", "Hey", "Эй"), Entry("C", "f", "4", "Ho", "Хо")])
    ids = [r[0] for r in s._con.execute("select id from lines order by id")]
    for i, st in zip(ids, ["failed", "done", "failed", "failed"]):
        s.save_result(i, st, "uk" if st == "done" else None, 5, "m", ["last_error:x"], [])
    s.close()
    return cfg, db


def _statuses(db):
    s = StateDB(db)
    try:
        return [r for r in s._con.execute("select label, status, attempts from lines order by id")]
    finally:
        s.close()


def test_requeue_failed_pilot(tmp_path, capsys):
    cfg, db = _config(tmp_path)
    assert main(["--config", str(cfg), "requeue", "--failed", "--pilot"]) == 0
    assert "2 failed lines set back to pending" in capsys.readouterr().out
    assert _statuses(db) == [("1", "pending", 0), ("2", "done", 5), ("3", "pending", 0),
                             ("4", "failed", 5)]


def test_requeue_all_done_archives(tmp_path, capsys):
    cfg, db = _config(tmp_path)
    assert main(["--config", str(cfg), "requeue", "--all-done", "--archives", "A,C"]) == 0
    assert _statuses(db)[1] == ("2", "pending", 0)
    assert main(["--config", str(cfg), "requeue", "--failed", "--prefix", "C/"]) == 0
    assert _statuses(db)[3] == ("4", "pending", 0)
    s = StateDB(db)
    assert s.counts(Selector(["A", "B", "C"], []))["pending"] == 2
    s.close()


def test_requeue_needs_selector_and_kind(tmp_path):
    import pytest
    cfg, _ = _config(tmp_path)
    for argv in (["requeue", "--failed"], ["requeue", "--pilot"],
                 ["requeue", "--failed", "--all-done", "--pilot"]):
        with pytest.raises(SystemExit):
            main(["--config", str(cfg), *argv])


def test_safe_console_backslashreplace():
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="cp1251", errors="strict")
    safe_console(out)
    print("Привіт 😀 ґ", file=out)
    out.flush()
    assert raw.getvalue() == "Привіт ".encode("cp1251") + b"\\U0001f600 " + "ґ\n".encode(
        "cp1251").replace(b"\n", b"\r\n" if raw.getvalue().endswith(b"\r\n") else b"\n")


def test_dashboard_command(tmp_path, capsys):
    cfg, db = _config(tmp_path)
    assert main(["--config", str(cfg), "dashboard"]) == 0
    page = db.parent / "dashboard.html"
    assert str(page.resolve()) in capsys.readouterr().out
    assert "ACNH" in page.read_text(encoding="utf-8")


def test_requeue_failed_all(tmp_path, capsys):
    cfg, db = _config(tmp_path)
    assert main(["--config", str(cfg), "requeue", "--failed", "--all"]) == 0
    assert [s for _, s, _ in _statuses(db)] == ["pending", "done", "pending", "pending"]


def test_bulk_order_loaded(tmp_path):
    from acnhua.config import load_config
    cfg, _ = _config(tmp_path)
    assert load_config(cfg).bulk_order == []
    cfg.write_text(cfg.read_text(encoding="utf-8") + "[bulk]\norder = ['C', 'A']\n", encoding="utf-8")
    assert load_config(cfg).bulk_order == ["C", "A"]


def _names_page(tmp_path, monkeypatch):
    import threading
    import webbrowser
    from acnhua.names import save_names
    from acnhua.names_server import make_server
    from acnhua.config import load_config
    cfg, _ = _config(tmp_path)
    monkeypatch.chdir(tmp_path)
    save_names(tmp_path / "names.tsv", [])
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url))
    server = make_server(tmp_path / "names.tsv", load_config(cfg), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return cfg, server, opened


def test_names_serve_on_busy_port_opens_running_page(tmp_path, monkeypatch, capsys):
    cfg, server, opened = _names_page(tmp_path, monkeypatch)
    port = server.server_address[1]
    try:
        assert main(["--config", str(cfg), "names", "serve", "--port", str(port)]) == 0
        assert opened == [f"http://127.0.0.1:{port}/"]
        assert "вже відкрита" in capsys.readouterr().out
        assert main(["--config", str(cfg), "names", "serve", "--check", "--port", str(port)]) == 0
        assert len(opened) == 2
    finally:
        server.shutdown()
        server.server_close()
    assert main(["--config", str(cfg), "names", "serve", "--check", "--port", str(port)]) == 1
    assert len(opened) == 2
