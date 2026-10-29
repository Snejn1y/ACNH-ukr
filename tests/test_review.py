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
