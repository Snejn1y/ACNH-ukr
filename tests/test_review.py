from acnhua.review import exam_items, parse_verdict, run_exam, score
from acnhua.series import SeriesEntry, save_series


def test_parse_verdict():
    assert parse_verdict("ОК") == (True, "")
    assert parse_verdict("→ ОК.") == (True, "")
    assert parse_verdict("ПОМИЛКА: «полосочний» — русизм") == (False, "«полосочний» — русизм")
    assert parse_verdict("Переклад гарний") is None
    assert parse_verdict("") is None


def test_exam_items_and_scoring(tmp_path):
    s, c = tmp_path / "s.tsv", tmp_path / "c.tsv"
    save_series(s, [SeriesEntry("striped", 9, "striped shirt", "", "полосочний", "у смужку",
                                True, True),
                    SeriesEntry("wooden", 9, "wooden chair", "", "дерев'яний", "дерев'яний",
                                True, True),
                    SeriesEntry("skip", 9, "", "", "x", "y", True, False)])     # not reviewed
    save_series(c, [SeriesEntry("frost moth", 0, "", "", "морозна міль", "морозна міль",
                                True, True)])
    items = exam_items(s, c)
    assert items == [("striped (у назвах: striped shirt)", "полосочний", True),
                     ("wooden (у назвах: wooden chair)", "дерев'яний", False),
                     ("frost moth", "морозна міль", False)]

    def llm(url, model, system, user, temperature, timeout):
        return "ПОМИЛКА: русизм" if "полосочний" in user or "міль" in user else "ОК"
    got = run_exam(llm, "u", ["m"], 5, items=items, progress=lambda *_: None)
    assert got["m"] == {"bad": 1, "caught": 1, "good": 2, "false_alarms": 1, "recall": 1.0,
                        "false_alarm_rate": 0.5, "unparsed": 0}
    assert got["dictionary"]["caught"] == 1          # "полосочний" is no Ukrainian word
    assert score([]) ["recall"] == 0.0


def test_exam_survives_a_runaway_answer_and_resumes(tmp_path):
    from acnhua.llm import LlmBadResponse
    items = [("a", "б", True), ("c", "д", False)]
    calls = []

    def llm(url, model, system, user, temperature, timeout):
        calls.append(user)
        if "б" in user:
            raise LlmBadResponse("answer cut")
        return "ОК"
    cache = tmp_path / "c.json"
    got = run_exam(llm, "u", ["m"], 5, items=items, progress=lambda *_: None, cache_path=cache)
    assert got["m"]["unparsed"] == 1 and got["m"]["caught"] == 1    # no answer: flagged
    run_exam(llm, "u", ["m"], 5, items=items, progress=lambda *_: None, cache_path=cache)
    assert len(calls) == 2                                          # second exam: all cached


def _names_db(tmp_path):
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    t = "{50.22:0000020030040200430402003004}"          # a 4-slot case table: a name string
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("String", "Item/a", "1", "frost lamp", f"ламп{t}"),
                       Entry("String", "Item/b", "1", "frost lamp", f"ламп{t}"),     # twin
                       Entry("String", "Item/a", "2", "moss rug", f"ковр{t}"),
                       Entry("String", "Item/a", "3", "plain", "простой")])         # no table
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    for i, uk in zip(ids, (f"ламп{t}", f"ламп{t}", f"кил{t}", "простий")):
        db.save_result(i, "done", uk, 1, "lapa", [], [])
    db.close()
    return tmp_path / "t.db", ids


def test_review_rounds(tmp_path):
    from acnhua.db import StateDB
    from acnhua.review import export_names, import_verdicts
    dbp, ids = _names_db(tmp_path)
    exp = tmp_path / "r1.tsv"
    assert export_names(dbp, exp, 1) == 2                       # twins once, plain row never
    rows = exp.read_text(encoding="utf-8").splitlines()
    assert rows[1].split("\t")[:2] == [str(ids[0]), "frost lamp"]
    ver = tmp_path / "v1.tsv"
    ver.write_text(f"{ids[0]}\tПОМИЛКА: зміст — lamp is a light\n{ids[2]}\tОК\n", encoding="utf-8")
    assert import_verdicts(dbp, exp, ver, 1) == {"ok": 1, "requeued": 1, "to_owner": 0,
                                                 "missing": 0}
    db = StateDB(dbp)
    st = {i: s for i, s in db._con.execute("SELECT id, status FROM lines")}
    assert st[ids[0]] == st[ids[1]] == "pending" and st[ids[2]] == "done"
    pend = db.next_pending(__import__("acnhua.db", fromlist=["Selector"]).Selector(["String"], []), 10)
    assert pend[0].review == "зміст — lamp is a light"   # the rejected translation is not shown
    assert export_names(dbp, tmp_path / "x.tsv", 1) == 0         # all of round 1 reviewed
    t = "{50.22:0000020030040200430402003004}"
    for i in ids[:2]:
        db.save_result(i, "done", f"світильник{t}", 1, "lapa", [], [])
    db.close()
    exp2 = tmp_path / "r2.tsv"
    assert export_names(dbp, exp2, 2) == 1                       # only the rejected one
    ver2 = tmp_path / "v2.tsv"
    ver2.write_text(f"{ids[0]}\tПОМИЛКА: ще не те\n", encoding="utf-8")
    assert import_verdicts(dbp, exp2, ver2, 3)["to_owner"] == 1
    db = StateDB(dbp)
    flags = [f for (f,) in db._con.execute("SELECT flags FROM lines WHERE id IN (?,?)", ids[:2])]
    assert all("review:ще не те" in f for f in flags)
    db.close()


def test_review_note_goes_to_prompt():
    from acnhua.db import Row
    from acnhua.prompt import name_messages
    row = Row(1, "String", "Item/a", "1", "frost lamp", "лампа", "pending", 0,
              review="попередній переклад «x» — зміст")
    _, user = name_messages(row, {}, None)
    assert "Зауваження рецензента" in user and "«x» — зміст" in user
    assert "RU" not in user


def _owner_db(tmp_path):
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    dbp = tmp_path / "t.db"
    t = "{50.22:0000020030040200430402003004}"
    db = StateDB(dbp)
    db.upsert_entries([Entry("String", "Item/a", "1", "frost lamp", f"{{50.0:010000cd}}фонар{t}"),
                       Entry("String", "Item/b", "1", "frost lamp", f"{{50.0:010000cd}}фонар{t}"),
                       Entry("String", "Item/a", "2", "red bench", f"{{50.0:010000cd}}стол{t}"),
                       Entry("String", "Item/a", "3", "fine lamp", f"{{50.0:010000cd}}лампочк{t}")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "done", f"морозн{t}", 1, "lapa", ["review:drops lamp"], [])
    db.save_result(ids[1], "done", f"морозн{t}", 1, "lapa", ["review:drops lamp"], [])
    db.save_result(ids[2], "failed", None, 5, "lapa", [], [])
    db.save_result(ids[3], "done", f"лампа{t}", 1, "lapa", [], [])
    db.close()
    return dbp, ids


def test_owner_list_has_flagged_and_failed_names_once(tmp_path):
    from acnhua.review import init_owner
    from acnhua.series import load_series
    dbp, ids = _owner_db(tmp_path)
    path = tmp_path / "o.tsv"
    assert init_owner(dbp, path) == 2
    a, b = load_series(path)
    assert a.term == f"frost lamp [{ids[0]}]" and a.examples == "drops lamp"
    assert a.chosen == a.proposal
    assert b.term == f"red bench [{ids[2]}]" and b.chosen == ""
    assert init_owner(dbp, path) == 0


def test_apply_owner_writes_all_rows_and_clears_the_flag(tmp_path):
    from dataclasses import replace
    from types import SimpleNamespace
    from acnhua.db import StateDB
    from acnhua.review import apply_owner, init_owner
    from acnhua.series import load_series, save_series
    dbp, ids = _owner_db(tmp_path)
    path = tmp_path / "o.tsv"
    init_owner(dbp, path)
    a, b = load_series(path)
    save_series(path, [replace(a, chosen="морозна лампа", reviewed=True), b])
    cfg = SimpleNamespace(paths=SimpleNamespace(db=dbp))
    assert apply_owner(cfg, path) == {"kept": 0, "written": 1, "failed": []}
    db = StateDB(dbp)
    rows = db._con.execute("SELECT status, uk, model, flags FROM lines WHERE id IN (?,?)",
                           ids[:2]).fetchall()
    db.close()
    assert all(s == "done" and m == "owner" and f == "[]" and "морозн" in u and "ламп" in u
               for s, u, m, f in rows)


def test_apply_owner_again_does_not_ask_the_model(tmp_path):
    from dataclasses import replace
    from types import SimpleNamespace
    from acnhua.review import apply_owner, init_owner
    from acnhua.series import load_series, save_series
    dbp, ids = _owner_db(tmp_path)
    path = tmp_path / "o.tsv"
    init_owner(dbp, path)
    a, b = load_series(path)
    save_series(path, [replace(a, chosen="морозна лампа", reviewed=True), b])
    cfg = SimpleNamespace(paths=SimpleNamespace(db=dbp))
    assert apply_owner(cfg, path)["written"] == 1

    def no_model(*_):
        raise AssertionError("the model was asked again")
    assert apply_owner(cfg, path, llm=no_model) == {"kept": 1, "written": 0, "failed": []}


def test_text_verdicts_requeue_the_line_and_its_twins(tmp_path):
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    from acnhua.review import import_text_verdicts
    dbp = tmp_path / "t.db"
    db = StateDB(dbp)
    db.upsert_entries([Entry("TalkNNpc", "B1_Bo/A", "1", "Wait!", "Стой!"),
                       Entry("TalkSNpc", "rco/A", "1", "Wait!", "Стой!"),
                       Entry("TalkNNpc", "B1_Bo/A", "2", "Hi!", "Привет!")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    for i, uk in zip(ids, ("Постой!", "Постой!", "Привіт!")):
        db.save_result(i, "done", uk, 1, "lapa", [], [])
    db.close()
    exp, ver = tmp_path / "e.tsv", tmp_path / "v.tsv"
    exp.write_text("id\tEN\tRU\tUK\tunknown_words\n"
                   f"{ids[0]}\tWait!\tСтой!\tПостой!\tпостой\n{ids[2]}\tHi!\tПривет!\tПривіт!\t\n",
                   encoding="utf-8")
    ver.write_text(f"{ids[0]}\tПОМИЛКА: русизм — «постой»\n{ids[2]}\tОК\n", encoding="utf-8")
    r = import_text_verdicts(dbp, exp, ver, 1)
    assert r == {"ok": 1, "requeued": 1, "to_owner": 0, "missing": 0}
    db = StateDB(dbp)
    st = [s for (s,) in db._con.execute("SELECT status FROM lines ORDER BY id")]
    assert st == ["pending", "pending", "done"] and "постой" in db.review_note(ids[0])
    db.close()


def test_export_text_rounds(tmp_path):
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    from acnhua.review import export_text
    dbp = tmp_path / "t.db"
    db = StateDB(dbp)
    db.upsert_entries([Entry("TalkSys", "a", "1", "Come on, come here quickly", "Ну давай, давай, иди сюда скорее"),
                       Entry("TalkSys", "a", "2", "Good morning", "Доброе утро"),
                       Entry("TalkSys", "a", "3", "Let's go", "Пошли"),
                       Entry("TalkSys", "a", "4", "Fine", "Ладно")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "done", "Ну давай, давай, иди сюда скоріше", 1, "m", [], [])
    db.save_result(ids[1], "done", "Добрий ранок", 1, "m", [], [])
    db.save_result(ids[2], "done", "Ходімо", 1, "m", ["unknown_word:ходімо"], [])
    db.save_result(ids[3], "done", "Гаразд", 1, "m", ["unknown_word:гаразд"], [])
    db._con.execute("INSERT INTO reviews VALUES(?,1,'Гаразд',0,'зміст','x')", (ids[3],))
    db._con.execute("INSERT INTO reviews VALUES(?,0,'Ходімо',0,'теги','x')", (ids[2],))
    db._con.commit()
    db.close()
    p = tmp_path / "r.tsv"
    assert export_text(dbp, p, 1) == 2          # similar to RU; unknown word (round 0 is no review)
    rows = [l.split("\t") for l in p.read_text(encoding="utf-8").splitlines()[1:]]
    assert [int(r[0]) for r in rows] == [ids[0], ids[2]] and rows[1][4] == "ходімо"
    assert export_text(dbp, p, 2) == 1          # the line rejected in round 1
    assert p.read_text(encoding="utf-8").splitlines()[1].startswith(f"{ids[3]}\t")
