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
    assert "lamp is a light" in pend[0].review and "попередній переклад" in pend[0].review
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
