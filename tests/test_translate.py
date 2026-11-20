from pathlib import Path

import pytest

from acnhua.config import Config, Ollama, Paths, Pilot
from acnhua.corpus import Entry
from acnhua.db import Selector, StateDB
from acnhua.llm import LlmUnavailable
from acnhua.tags import Tag
from acnhua.translate import RETRY_DELAYS, place_tags_plain, restore_edges, run, translate_entry

NAME = str(Tag(115, 0, "", False))          # {115.0}, plain placeholder
COLOR = str(Tag(0, 3, "0500", False))       # {0.3:0500}, plain placeholder
GENDER = str(Tag(50, 6, "000002003004", False))  # {50.6:…}, variant tag


@pytest.fixture(autouse=True)
def _hermetic_cwd(tmp_path, monkeypatch):
    """run() resolves names.tsv from the cwd: never read the live repo-root file."""
    monkeypatch.chdir(tmp_path)


class FakeLlm:
    """Same signature as llm.chat; returns scripted answers in order (last one repeats)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, model, system, user, temperature, timeout):
        self.calls.append({"model": model, "temperature": temperature,
                           "system": system, "user": user})
        a = self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]
        if isinstance(a, BaseException):
            raise a
        return a


def fake_llm_returning(*answers):
    return FakeLlm(*answers)


def _cfg(tmp_path):
    gl = tmp_path / "glossary.txt"
    gl.write_text("island = острів\n", encoding="utf-8")
    rs = tmp_path / "rusisms.txt"
    rs.write_text("# test\nприймати участь\n", encoding="utf-8")
    return Config(
        Paths(Path("romfs/Message"), tmp_path / "state" / "t.db", tmp_path / "mod",
              gl, tmp_path / "overrides.tsv", rs),
        Ollama("http://127.0.0.1:1/v1", 5, "lapa-iq4", "lapa", [0.2, 0.5, 0.7]),
        Pilot(["A"], []),
    )


def _entry(en=f"Hello, {NAME}!", ru=f"Привет, {NAME}!"):
    return Entry("A", "f", "l", en, ru)


def test_success_first_try(tmp_path):
    llm = fake_llm_returning("Привіт, [[0]]!")
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done"
    assert r.attempts == 1
    assert r.model == "lapa-iq4"
    assert r.uk == f"Привіт, {NAME}!"
    assert r.flags == []
    assert llm.calls[0]["temperature"] == 0.2


def test_escalates_to_secondary(tmp_path):
    llm = fake_llm_returning("Привыт, [[0]]!", "Привыт, [[0]]!", "Привыт, [[0]]!",
                             "Привіт, [[0]]!")
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done"
    assert r.model == "lapa"
    assert r.attempts == 4
    assert [(c["model"], c["temperature"]) for c in llm.calls] == [
        ("lapa-iq4", 0.2), ("lapa-iq4", 0.5), ("lapa-iq4", 0.7), ("lapa", 0.2)]
    assert "Попередня спроба" not in llm.calls[0]["user"]
    assert "ru_letters" in llm.calls[1]["user"]


def test_plain_fallback(tmp_path):
    e = _entry(en=f"Oh!{COLOR} What a pity.", ru=f"Ох!{COLOR} Как жаль.")
    llm = fake_llm_returning("Ох! Шкода.", "Ох! Шкода.", "Ох! Шкода.", "Ох! Шкода.",
                             "Ох! Шкода.")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done"
    assert r.attempts == 5
    assert r.model == "lapa-iq4"
    assert "tags_auto_placed" in r.flags
    assert r.uk == f"Ох!{COLOR} Шкода."
    assert "[[0]]" not in llm.calls[4]["user"]


def test_plain_fallback_not_for_variant_tags(tmp_path):
    e = _entry(en="You came!", ru=f"Ты приш{GENDER}!")
    llm = fake_llm_returning("Ти прийшов!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "failed"
    assert r.attempts == 4
    assert r.uk is None
    assert len(llm.calls) == 4


def test_no_fallback_for_tagless_ru(tmp_path):
    e = _entry(en="Hello!", ru="Привет!")
    llm = fake_llm_returning("Привыт!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "failed"
    assert r.attempts == 4


def test_empty_source_skipped(tmp_path):
    llm = fake_llm_returning("x")
    for en, ru in (("", "Привет"), ("Hello", "")):
        r = translate_entry(_entry(en=en, ru=ru), _cfg(tmp_path), {}, [], llm=llm)
        assert r.status == "skipped"
        assert r.attempts == 0
    assert llm.calls == []


def test_soft_flags_and_terms(tmp_path):
    e = _entry(en="Welcome to the island!", ru="Добро пожаловать на остров!")
    llm = fake_llm_returning("Ласкаво просимо на острів, OK!")
    r = translate_entry(e, _cfg(tmp_path), {"island": "острів", "bell": "дзвін"}, [], llm=llm)
    assert r.status == "done"
    assert r.terms == ["island"]
    assert "latin:OK" in r.flags
    assert "island = острів" in llm.calls[0]["user"]


def test_apostrophe_normalized(tmp_path):
    e = _entry(en="Family!", ru="Семья!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Сім’я!"))
    assert r.uk == "Сім'я!"


def _seed(cfg, n=2):
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", f"L{i}", f"Hello {i}", f"Привет {i}") for i in range(n)]
                      + [Entry("A", "f", "E", "", "")])
    db.close()


def _statuses(cfg):
    db = StateDB(cfg.paths.db)
    rows = db._con.execute("select label, status, attempts, uk from lines order by id").fetchall()
    db.close()
    return rows


def test_ollama_down_keeps_pending(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    llm = fake_llm_returning(LlmUnavailable("connection refused"))
    slept = []
    counts = run(cfg, Selector(["A"], []), None, llm=llm, sleep=slept.append, charset=None)
    assert slept == list(RETRY_DELAYS)              # backoff ~10 min in all, then stop
    assert sum(slept) <= 600 and slept[0] == 10
    assert len(llm.calls) == 1 + len(RETRY_DELAYS)
    assert counts["pending"] == 3
    assert counts["failed"] == 0
    assert [r[1:3] for r in _statuses(cfg)] == [("pending", 0)] * 3


def test_run_resumes(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    sel = Selector(["A"], [])
    llm1 = fake_llm_returning("Привіт!")
    c1 = run(cfg, sel, 0.0, llm=llm1, charset=None)
    assert len(llm1.calls) == 1
    assert c1["done"] == 1 and c1["pending"] == 2
    llm2 = fake_llm_returning("Привіт!")
    c2 = run(cfg, sel, None, llm=llm2, charset=None)
    assert len(llm2.calls) == 1          # only L1; L0 not re-translated, E skipped
    assert c2 == {"pending": 0, "done": 2, "failed": 0, "skipped": 1}
    rows = _statuses(cfg)
    assert rows[0][:3] == ("L0", "done", 1)
    assert rows[2][:3] == ("E", "skipped", 0)


def test_run_ctrl_c_clean_stop(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    llm = fake_llm_returning("Привіт!", KeyboardInterrupt())
    counts = run(cfg, Selector(["A"], []), None, llm=llm, charset=None)
    assert counts["done"] == 1 and counts["pending"] == 2


def test_place_tags_plain_positions():
    assert place_tags_plain("Ох!{10.2} Как жаль.", "Ох! Шкода.") == "Ох!{10.2} Шкода."


def test_place_tags_plain_edges_and_order():
    a, b = "{0.3:0500}", "{0.3:ffff}"
    assert place_tags_plain(f"{a}Привет{b}", "Привіт") == f"{a}Привіт{b}"
    assert place_tags_plain(f"{a}{b}Привет", "Привіт") == f"{a}{b}Привіт"
    assert place_tags_plain("Один два три", "Один два три") == "Один два три"
    out = place_tags_plain(f"Раз{a} два{b} три", "Раз два три")
    assert out.index(a) < out.index(b)
    assert place_tags_plain(f"Ты приш{GENDER}!", "Ти прийшов!") is None


# ---------------------------------------------------------------- robustness (timeout / unexpected errors)

def test_timeout_escalates_and_can_end_done(tmp_path):
    from acnhua.llm import LlmTimeout
    llm = fake_llm_returning(LlmTimeout("read timed out"), LlmTimeout("read timed out"),
                             "Привіт, [[0]]!")
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done"
    assert r.attempts == 3
    assert "timeout" in llm.calls[1]["user"]


def test_timeouts_everywhere_end_failed(tmp_path):
    from acnhua.llm import LlmTimeout
    llm = fake_llm_returning(LlmTimeout("read timed out"))
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "failed"
    assert r.attempts == 5


def test_chat_distinguishes_timeout_from_unreachable(monkeypatch):
    import urllib.error
    import urllib.request
    from acnhua import llm as llm_mod

    def boom(exc):
        def f(*a, **k):
            raise exc
        return f

    monkeypatch.setattr(urllib.request, "urlopen", boom(TimeoutError("timed out")))
    with pytest.raises(llm_mod.LlmTimeout):
        llm_mod.chat("http://x", "m", "s", "u", 0.2, 1)
    monkeypatch.setattr(urllib.request, "urlopen",
                        boom(urllib.error.URLError(ConnectionRefusedError("refused"))))
    with pytest.raises(llm_mod.LlmUnavailable) as ei:
        llm_mod.chat("http://x", "m", "s", "u", 0.2, 1)
    assert not isinstance(ei.value, llm_mod.LlmTimeout)


def test_unexpected_exception_marks_failed_and_continues(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    llm = fake_llm_returning(RuntimeError("boom"), "Привіт!")
    counts = run(cfg, Selector(["A"], []), None, llm=llm, charset=None)
    assert counts == {"pending": 0, "done": 1, "failed": 1, "skipped": 1}
    db = StateDB(cfg.paths.db)
    flags = db._con.execute("select flags from lines where label='L0'").fetchone()[0]
    db.close()
    assert "error:RuntimeError" in flags


def test_single_line_source_never_wrapped(tmp_path):
    e = _entry(en="Happy birthday!", ru="С днем рождения!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Аааа бббб вввв гггг!"))
    assert r.status == "done"
    assert r.uk == "Аааа бббб вввв гггг!"
    assert "too_long" in r.flags


def test_multi_line_source_still_wrapped(tmp_path):
    e = _entry(en="Happy\nbirthday!", ru="С днем\nрождения!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Аааа бббб вввв гггг!"))
    assert r.uk == "Аааа бббб\nвввв\nгггг!"   # max_len 9


# ---------------------------------------------------------------- final review fixes

def test_edge_whitespace_restored(tmp_path):
    # model answers come back stripped; RU edge whitespace (space, NBSP, newline) is put back
    e = _entry(en=" Bells", ru=" динь")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("дзень"))
    assert r.status == "done" and r.uk == " дзень"
    e = _entry(en="Hi\n", ru="Привет\n")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Привіт"))
    assert r.uk == "Привіт\n"
    e = _entry(en="\xa0Hi, {115.0}", ru=f"\xa0Привет, {NAME}")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("  Привіт, [[0]] "))
    assert r.uk == f"\xa0Привіт, {NAME}"


def test_restore_edges():
    assert restore_edges("x", " a \n") == " x \n"
    assert restore_edges(" x\n", "a") == "x"
    assert restore_edges("{0.4}x", "") == "{0.4}x"


def test_no_letter_lines_keep_ru(tmp_path):
    llm = fake_llm_returning("x")
    for en, ru in [(": ", ": "), ("\xa0=\xa0", "\xa0=\xa0"), (f"{NAME}!", f"{NAME}!")]:
        r = translate_entry(_entry(en=en, ru=ru), _cfg(tmp_path), {}, [], llm=llm)
        assert r.status == "skipped" and r.uk is None
    assert llm.calls == []


def test_failed_records_last_error(tmp_path):
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=fake_llm_returning("Привыт, [[0]]!"))
    assert r.status == "failed"
    assert len(r.flags) == 1 and r.flags[0].startswith("last_error:ru_letters")
    long = "Привіт " + "[[9]]" * 200
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=fake_llm_returning(long))
    assert r.flags[0].startswith("last_error:") and len(r.flags[0]) <= 300


def test_bad_response_is_failed_attempt(tmp_path):
    from acnhua.llm import LlmBadResponse
    llm = fake_llm_returning(LlmBadResponse("HTTP 500: boom"), "Привіт, [[0]]!")
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and r.attempts == 2
    assert "Попередня спроба" not in llm.calls[1]["user"]    # not the model's mistake
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning(LlmBadResponse("malformed response")))
    assert r.status == "failed" and r.attempts == 5
    assert r.flags[0].startswith("last_error:bad_response")


def test_model_missing_stops_run_without_retry(tmp_path, capsys):
    from acnhua.llm import LlmModelMissing
    cfg = _cfg(tmp_path)
    _seed(cfg)
    llm = fake_llm_returning(LlmModelMissing("model 'lapa-iq4' not found at http://x (HTTP 404)"))
    slept = []
    counts = run(cfg, Selector(["A"], []), None, llm=llm, sleep=slept.append, charset=None)
    assert len(llm.calls) == 1 and slept == []
    assert counts["pending"] == 3
    assert "lapa-iq4" in capsys.readouterr().out


def test_unreachable_then_back_continues(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    down = LlmUnavailable("connection refused")
    llm = fake_llm_returning(down, down, "Привіт!")
    slept = []
    counts = run(cfg, Selector(["A"], []), None, llm=llm, sleep=slept.append, charset=None)
    assert slept == [10, 20]
    assert counts == {"pending": 0, "done": 2, "failed": 0, "skipped": 1}


def test_ctrl_c_during_retry_wait(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)

    def sleep(_):
        raise KeyboardInterrupt

    llm = fake_llm_returning(LlmUnavailable("connection refused"))
    counts = run(cfg, Selector(["A"], []), None, llm=llm, sleep=sleep, charset=None)
    assert counts["pending"] == 3 and len(llm.calls) == 1


def test_bad_char_whitelist(tmp_path):
    charset = frozenset("Привітня, !") | frozenset("[]0")
    llm = fake_llm_returning("Привіт, [[0]] 😀!", "Привіт, [[0]] 你!", "Привіт, [[0]]!")
    r = translate_entry(_entry(), _cfg(tmp_path), {}, [], llm=llm, charset=charset)
    assert r.status == "done" and r.attempts == 3
    assert "bad_char" in llm.calls[1]["user"] and "U+1F600" in llm.calls[1]["user"]


def test_run_uses_cached_charset(tmp_path):
    from acnhua.checks import charset_path
    cfg = _cfg(tmp_path)
    _seed(cfg)
    run(cfg, Selector(["A"], []), 0.0, llm=fake_llm_returning("Привіт 0"))  # builds the cache
    assert charset_path(cfg.paths.db).is_file()
    counts = run(cfg, Selector(["A"], []), None, llm=fake_llm_returning("Привіт 😀"))
    assert counts["failed"] == 1


def test_tags_reordered_soft_flag(tmp_path):
    e = _entry(en="One{10.2} two{20.1:0300} three", ru="Один{10.2} два{20.1:0300} три")
    r = translate_entry(e, _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("Перший[[1]] другий[[0]] третій"))
    assert r.status == "done" and "tags_reordered" in r.flags


def test_plain_mode_rejects_marker_syntax(tmp_path):
    e = _entry(en="Oh!{10.2} Too bad.", ru="Ох!{10.2} Как жаль.")
    llm = fake_llm_returning(*["Ох! Шкода."] * 4, "Ох![[0]] Шкода.")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "failed" and len(llm.calls) == 5
    assert r.flags == ["last_error:stray_bracket"]


# ---------------------------------------------------------------- task 8b: full-form variants

def test_variant_line_full_forms_end_to_end(tmp_path):
    from acnhua.tags import decode_variants, split_markup
    e = _entry(en="Ready?", ru=f"Ты готов{GENDER}?")
    llm = fake_llm_returning("Ти {0:готовий|готова}?")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert "Ты {0:готов|готова}?" in llm.calls[0]["user"]
    assert r.status == "done" and r.attempts == 1
    parts = split_markup(r.uk)
    assert parts[0] == "Ти готов" and parts[2] == "?"
    assert decode_variants(parts[1]) == ("", ["ий", "а"])
    assert "variants_same_as_ru" not in r.flags


def test_variant_copied_ru_forms_is_soft(tmp_path):
    e = _entry(en="Ready?", ru=f"Ты готов{GENDER}?")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Ти {0:готов|готова}?"))
    assert r.status == "done" and "variants_same_as_ru" in r.flags
    assert r.uk == f"Ти готов{GENDER}?"


def test_summary_keeps_hinted_errors():
    from acnhua.translate import _summary
    errs = [f"[[{i}]] x0" for i in range(60)] + ["ru_letters", "bad_char:U+1F600"]
    s = _summary(errs)
    assert len(s) <= 300
    assert s.startswith("ru_letters; bad_char:U+1F600; [[0]] x0")
    assert s.endswith("...")
    assert _summary(["a", "b"]) == "a; b"


def test_typographic_quotes_normalized(tmp_path):
    e = _entry(en=f"Say \"hi\", {NAME}!", ru=f"Скажи «привет», {NAME}!")
    r = translate_entry(e, _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("Скажи „привіт“, [[0]]! Це ‘м’ята’."))
    assert r.status == "done"
    assert r.uk == f"Скажи «привіт», {NAME}! Це 'м'ята'."


def test_run_logs_run_and_writes_dashboard(tmp_path):
    cfg = _cfg(tmp_path)
    _seed(cfg)
    run(cfg, Selector(["A"], []), None, llm=fake_llm_returning("Привіт!"), charset=None)
    db = StateDB(cfg.paths.db)
    r = db.runs(5)[0]
    db.close()
    assert r["ended"] and r["reason"] == "no pending lines left" and r["processed"] == 3
    assert (cfg.paths.db.parent / "dashboard.html").is_file()


def test_run_priority_order(tmp_path):
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "a", "Apple", "Яблоко"), Entry("B", "f", "b", "Pear", "Груша")])
    db.close()
    seen = []
    def llm(url, model, system, user, temperature, timeout):
        seen.append(user)
        return "Привіт!"
    run(cfg, Selector(["A", "B"], []), None, llm=llm, charset=None, priority=["B"])
    assert len(seen) == 2 and "Pear" in seen[0] and "Apple" in seen[1]


def _name(en="Blathers", chosen="Блезерс", file="Npc/STR_SNpcName", label="x"):
    from acnhua.names import NameEntry
    return NameEntry(f"{file}|{label}", en, "", chosen, "", "", chosen, "base", [], "fallback",
                     "m", False, "")


def test_translate_entry_name_missing_flag(tmp_path):
    e = _entry(en="Ask Blathers.", ru="Спроси.")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("Спитай сову."),
                        names=[_name()])
    assert r.status == "done" and "name_missing:Blathers" in r.flags
    llm = fake_llm_returning("Спитай Блезерсу.")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm, names=[_name()])
    assert not any(f.startswith("name_missing") for f in r.flags)
    assert "Blathers = Блезерс" in llm.calls[0]["user"]


def test_translate_entry_name_inside_glossary_term_not_missing(tmp_path):
    e = _entry(en="K.K. Slider plays.", ru="Играет.")
    r = translate_entry(e, _cfg(tmp_path), {"K.K. Slider": "К. К. Слайдер"}, [],
                        llm=fake_llm_returning("Грає Слайдер."),
                        names=[_name(en="K.K.", chosen="К. К.")])
    assert r.status == "done" and not any(f.startswith("name_missing") for f in r.flags)


def test_run_applies_names_first(tmp_path, monkeypatch, capsys):
    from acnhua.names import save_names
    monkeypatch.chdir(tmp_path)
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("String", "Npc/STR_SNpcName", "x", "Blathers", "Блезерс"),
                       Entry("String", "Npc/STR_Dialog", "d", "Hello", "Привет")])
    db.close()
    save_names(tmp_path / "names.tsv", [_name()])
    llm = fake_llm_returning("Привіт!")
    run(cfg, Selector(["String"], []), None, llm=llm, charset=None)
    assert len(llm.calls) == 1 and "Hello" in llm.calls[0]["user"]
    db = StateDB(cfg.paths.db)
    row = db._con.execute("select status, model, uk from lines where label='x'").fetchone()
    db.close()
    assert row == ("done", "glossary", "Блезерс")
    assert "[run] names: 1 name strings written, 0 failed" in capsys.readouterr().out


def _seed_names_and_dialogue(cfg):
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("String", "Npc/STR_SNpcName", "x", "Blathers", "Блезерс"),
                       Entry("String", "Npc/STR_Dialog", "d", "Hello", "Привет")])
    db.close()


def _name_row(cfg):
    db = StateDB(cfg.paths.db)
    row = db._con.execute("select status from lines where label='x'").fetchone()
    db.close()
    return row[0]


def test_run_survives_broken_names(tmp_path, monkeypatch, capsys):
    import acnhua.translate as tr
    cfg = _cfg(tmp_path)
    _seed_names_and_dialogue(cfg)
    (tmp_path / "names.tsv").write_text("key\n", encoding="utf-8")

    def boom(path):
        raise ValueError("bad file")
    monkeypatch.setattr(tr, "load_names", boom)
    llm = fake_llm_returning("Привіт!")
    run(cfg, Selector(["String"], []), None, llm=llm, charset=None)
    assert len(llm.calls) == 1 and "Hello" in llm.calls[0]["user"]
    assert "[run] names skipped: ValueError: bad file" in capsys.readouterr().out
    db = StateDB(cfg.paths.db)
    assert db.runs(5)
    db.close()


def test_run_never_sends_name_rows(tmp_path):
    cfg = _cfg(tmp_path)
    _seed_names_and_dialogue(cfg)
    llm = fake_llm_returning("Привіт!")
    run(cfg, Selector(["String"], []), None, llm=llm, charset=None, names_path=None)
    assert len(llm.calls) == 1 and "Hello" in llm.calls[0]["user"]
    assert _name_row(cfg) == "pending"


# ---------------------------------------------------------------- names of things (case tables)

def _case(*v):
    from acnhua.tags import encode_variants
    return str(encode_variants(50, 22, "", list(v)))


def test_name_row_is_translated_from_en_then_declined(tmp_path):
    pytest.importorskip("pymorphy3")
    ru = "{50.0:010000cd}стеллаж" + _case("", "", "у", "а") + " для шляп"
    e = Entry("String", "Item/STR_ItemName_00_Ftr", "x", "{50.0:000103cd}hat shelf", ru)
    llm = FakeLlm("флафінгова шафа для капелюхів",       # made-up adjective: the model declines
                  "флафінгова шафа для капелюхів|флафінгову шафу для капелюхів|"
                  "флафінговій шафі для капелюхів|флафінгової шафи для капелюхів")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and r.attempts == 1
    assert r.uk.startswith("{50.0:020000cd}флафінгов") and r.uk.endswith(" для капелюхів")
    assert "hat shelf" in llm.calls[0]["user"] and "стеллаж" in llm.calls[0]["user"]
    assert "{" not in llm.calls[0]["user"]                 # no markup goes to the model
    assert llm.calls[1]["user"] == "Назва: флафінгова шафа для капелюхів"
    assert "variants_same_as_ru" not in r.flags and "tags_reordered" not in r.flags


def test_name_row_bad_forms_retry_then_fail(tmp_path):
    ru = "{50.0:020000cd}полк" + _case("а", "у", "е", "и")
    e = Entry("String", "Item/x", "x", "shelf", ru)
    llm = FakeLlm(*["флафінка", "флафінка|флафінку"] * 4)   # every forms answer is short
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "failed" and r.attempts == 4         # 3 temperatures + secondary
    assert "forms_count" in r.flags[0]
    assert llm.calls[2]["user"].count("Попередня спроба") == 0   # name step gets no forms hint


def test_name_row_russian_answer_is_rejected(tmp_path):
    ru = "{50.0:020000cd}полк" + _case("а", "у", "е", "и")
    e = Entry("String", "Item/x", "x", "shelf", ru)
    llm = FakeLlm("этажерка", "полиця", "полиця|полицю|полиці|полиці")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and r.attempts == 2


def test_name_row_case_forms_fixed_by_dictionary(tmp_path):
    pytest.importorskip("pymorphy3")
    ru = "{50.0:020000cd}плать" + _case("е", "е", "ю", "я")
    e = Entry("String", "Item/x", "x", "dress", ru)
    llm = FakeLlm("флафінгова сукня", "флафінгова сукня|флафінгову сукня|флафінговій сукня|"
                  "флафінгової сукні")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and "forms_fixed:2" in r.flags
    from acnhua.tags import variant_forms
    assert ("сукня", "сукню", "сукні", "сукні") in variant_forms(r.uk)
    assert r.uk.startswith("{50.0:020000cd}")


def test_name_row_declined_by_dictionary_without_forms_call(tmp_path):
    pytest.importorskip("pymorphy3")
    ru = "{50.0:020000cd}стен" + _case("а", "у", "е", "ы")
    e = Entry("String", "Item/x", "x", "orange wall", ru)
    llm = FakeLlm("помаранчева стіна")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and len(llm.calls) == 1
    from acnhua.tags import variant_forms
    assert ("стіна", "стіну", "стіні", "стіни") in variant_forms(r.uk)


def test_name_row_disagreement_is_fixed_by_dictionary(tmp_path):
    pytest.importorskip("pymorphy3")
    ru = "{50.0:050000cd}двер" + _case("и", "и", "ям", "ей")
    e = Entry("String", "Item/x", "x", "brown door", ru)
    llm = FakeLlm("коричнева двері")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and r.attempts == 1 and len(llm.calls) == 1
    assert r.uk.startswith("{50.0:050000cd}коричнев") and "forms_fixed:agree" in r.flags


def test_name_row_unknown_word_flagged(tmp_path):
    pytest.importorskip("pymorphy3")
    ru = "{50.0:020000cd}изгород" + _case("ь", "ь", "и", "и")
    e = Entry("String", "Item/x", "x", "straw fence", ru)
    llm = FakeLlm("соломенна огорожа", "соломенна огорожа|соломенну огорожу|соломенній огорожі|"
                  "соломенної огорожі")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and "unknown_word:соломенна" in r.flags


def test_run_translates_identical_lines_once(tmp_path):
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "a", "White", "Белый"),
                       Entry("A", "g", "b", "White", "Белый"),
                       Entry("A", "h", "c", "White", "Белая"),       # other RU: own translation
                       Entry("A", "f", "d", "Black", "Черный")])
    db.close()
    llm = fake_llm_returning("Білий")
    counts = run(cfg, Selector(["A"], []), None, llm=llm, charset=None)
    assert counts["done"] == 4 and len(llm.calls) == 3
    rows = {r[0]: r for r in _statuses(cfg)}
    assert rows["b"][1:] == rows["a"][1:]                               # same uk, attempts


def test_run_does_not_copy_failures(tmp_path):
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "a", "White", "Белый"),
                       Entry("A", "g", "b", "White", "Белый")])
    db.close()
    llm = fake_llm_returning("Белый")                                   # russian: fails
    counts = run(cfg, Selector(["A"], []), None, llm=llm, charset=None)
    assert counts["failed"] == 2


def test_run_uses_series_terms_for_name_strings_only(tmp_path):
    from acnhua.series import SeriesEntry, save_series
    cfg = _cfg(tmp_path)
    series = tmp_path / "series.tsv"
    save_series(series, [SeriesEntry("frostfern", 3, "", "", "", "із морозної папороті", True,
                                     False)])
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("String", "Item/x", "i", "frostfern bed", "кровать"),
                       Entry("A", "f", "d", "I love frostfern things", "Люблю такое")])
    db.close()
    llm = fake_llm_returning("Ліжко")
    run(cfg, Selector(["String", "A"], []), None, llm=llm, charset=None, names_path=None,
        series_path=series)
    by_en = {("frostfern bed" in c["user"]): c["user"] for c in llm.calls}
    assert "frostfern = із морозної папороті" in by_en[True]
    assert "із морозної" not in by_en[False]


def test_series_words_are_hints_and_a_glossary_term_overrides_them(tmp_path):
    from acnhua.prompt import SERIES_HINT
    series = {"frostfern": "із морозної папороті"}
    llm = fake_llm_returning("Ліжко")
    translate_entry(_entry(en="frostfern bed", ru="кровать"), _cfg(tmp_path), {}, [], llm=llm,
                    series=series)
    user = llm.calls[0]["user"]
    assert SERIES_HINT + "\nfrostfern = із морозної папороті" in user
    assert "Глосарій" not in user                          # not a binding term
    llm = fake_llm_returning("Ліжко")
    translate_entry(_entry(en="frostfern bed", ru="кровать"), _cfg(tmp_path),
                    {"frostfern bed": "морозне ліжко"}, [], llm=llm, series=series)
    user = llm.calls[0]["user"]
    assert "frostfern bed = морозне ліжко" in user and "із морозної" not in user


def test_run_critters_bind_names_and_hint_dialogue(tmp_path):
    from acnhua.prompt import SERIES_HINT
    from acnhua.series import SeriesEntry, save_series
    cfg = _cfg(tmp_path)
    critters = tmp_path / "critters.tsv"
    save_series(critters, [SeriesEntry("frost moth", 0, "", "", "", "морозна міль", True, True)])
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("String", "Item/x", "i", "frost moth", "моль"),
                       Entry("A", "f", "d", "A frost moth flew by", "Пролетела моль")])
    db.close()
    llm = fake_llm_returning("Міль")
    run(cfg, Selector(["String", "A"], []), None, llm=llm, charset=None, names_path=None,
        series_path=None, critters_path=critters)
    by_en = {("flew" in c["user"]): c["user"] for c in llm.calls}
    assert "Глосарій:\nfrost moth = морозна міль" in by_en[False]
    assert SERIES_HINT + "\nfrost moth = морозна міль" in by_en[True]


def test_latin_brand_kept_or_retried(tmp_path):
    llm = fake_llm_returning("Подарунок від Зібзаба", "Подарунок від Zibzab")
    r = translate_entry(_entry(en="A gift from Zibzab", ru="Подарок от Zibzab"), _cfg(tmp_path),
                        {}, [], llm=llm)
    assert r.status == "done" and "Zibzab" in r.uk and len(llm.calls) == 2


def test_mailcheck_word_lists_are_skipped(tmp_path):
    from acnhua.corpus import Entry
    llm = fake_llm_returning("x")
    r = translate_entry(Entry("String", "MailCheck/STR_Mailcheck", "001", "abo\nabr", "аба\nабб"),
                        _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "skipped" and not llm.calls


def test_unknown_word_gets_one_more_try(tmp_path):
    from acnhua.corpus import Entry
    llm = fake_llm_returning("Постой!", "Зачекай!")
    r = translate_entry(Entry("TalkSNpc", "x/S", "1", "Wait!", "Стой!"), _cfg(tmp_path), {}, [],
                        llm=llm)
    assert r.status == "done" and r.uk == "Зачекай!" and r.attempts == 2
    assert "постой" in llm.calls[1]["user"] and "unknown_word" in llm.calls[1]["user"]


def test_unknown_word_retry_keeps_the_better_answer(tmp_path):
    from acnhua.corpus import Entry
    llm = fake_llm_returning("Постой!", "Постой, нет!", "Зачекай!")
    r = translate_entry(Entry("TalkSNpc", "x/S", "1", "Wait!", "Стой!"), _cfg(tmp_path), {}, [],
                        llm=llm)
    assert r.uk == "Постой!" and r.attempts == 2 and len(llm.calls) == 2
    assert "unknown_word:постой" in r.flags


def test_lines_the_russian_version_kept_in_english_are_skipped(tmp_path):
    from acnhua.corpus import Entry
    llm = fake_llm_returning("x")
    r = translate_entry(Entry("String", "STR_StaffList_Name", "1", "Aya Kyogoku", "Aya Kyogoku"),
                        _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "skipped" and not llm.calls
    r = translate_entry(Entry("String", "X", "1", "Hello", "Hello"), _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("Привіт"))
    assert r.status == "skipped"


def test_no_secondary_model_when_config_has_none(tmp_path):
    from dataclasses import replace
    from acnhua.corpus import Entry
    cfg = _cfg(tmp_path)
    cfg = replace(cfg, ollama=replace(cfg.ollama, secondary=""))
    llm = fake_llm_returning("Ыыы")        # Russian-only letters: every attempt fails
    r = translate_entry(Entry("String", "X", "1", "Hello", "Привет"), cfg, {}, [], llm=llm)
    assert r.status == "failed" and {c["model"] for c in llm.calls} == {"lapa-iq4"}


def test_rejected_line_uses_en_as_markup_template(tmp_path):
    from acnhua.db import Row
    llm = fake_llm_returning("[[0]]Зачекай, друже!")
    row = Row(1, "TalkNNpc", "B1_Bo/A", "1", "{0.4}Wait, pal!", "{0.4}Стой, дружище!", "pending", 0,
              review="попередній переклад «Постой» — русизм")
    r = translate_entry(row, _cfg(tmp_path), {}, [], llm=llm)
    user = llm.calls[0]["user"]
    assert r.status == "done" and "Стой" not in user and "русизм" in user
    assert "[[0]]Wait, pal!" in user
    assert r.uk == "{0.4}Зачекай, друже!" and "auto_placed" not in " ".join(r.flags)


def test_rejected_line_with_other_tags_keeps_ru_template(tmp_path):
    from acnhua.db import Row
    llm = fake_llm_returning("[[0]]Зачекай, [[1]]!")
    row = Row(1, "TalkNNpc", "B1_Bo/A", "1", "{0.4}Wait, pal!", "{0.4}Стой, {0.4}друг!", "pending", 0,
              review="зміст")
    r = translate_entry(row, _cfg(tmp_path), {}, [], llm=llm)
    assert "RU (шаблон розмітки)" in llm.calls[0]["user"] and r.status == "done"


def test_rejected_line_on_en_template_rejects_english_echo(tmp_path):
    from acnhua.db import Row
    llm = fake_llm_returning("[[0]]Wait, друже!", "[[0]]Зачекай, друже!")
    row = Row(1, "TalkNNpc", "B1_Bo/A", "1", "{0.4}Wait, pal!", "{0.4}Стой, дружище!", "pending", 0,
              review="русизм")
    r = translate_entry(row, _cfg(tmp_path), {}, [], llm=llm)
    assert r.uk == "{0.4}Зачекай, друже!" and len(llm.calls) == 2   # the echo was rejected


def test_rejected_line_falls_back_to_ru_template(tmp_path):
    from acnhua.db import Row
    llm = fake_llm_returning("Зачекай, друже!", "[[0]]Зачекай, друже!")
    row = Row(1, "TalkNNpc", "B1_Bo/A", "1", "{0.4}Wait, pal!", "{0.4}Стой, дружище!", "pending", 0,
              review="русизм")
    r = translate_entry(row, _cfg(tmp_path), {}, [], llm=llm)
    assert "EN (шаблон розмітки і зміст)" in llm.calls[0]["user"]
    assert "RU (шаблон розмітки)" in llm.calls[1]["user"]
    assert r.status == "done" and r.uk == "{0.4}Зачекай, друже!"


NICK = "{110.5}"


def test_en_only_insertion_kept_from_stand_in_markup_mode(tmp_path):
    # RU dropped the nickname EN has: the model keeps <прізвисько>, it becomes the EN tag
    e = Entry("Mail", "f", "l", f"{COLOR}Hi{COLOR}, {NICK}!", f"{COLOR}Привет{COLOR}!")
    llm = fake_llm_returning("[[0]]Привіт[[1]], <прізвисько>!")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert r.status == "done" and r.uk == f"{COLOR}Привіт{COLOR}, {NICK}!"
    assert "Виняток: <прізвисько>" in llm.calls[0]["user"]


def test_en_only_insertion_plain_mode(tmp_path):
    e = Entry("Mail", "f", "l", f"So, how goes it, {NICK}?", "Как делишки, козявка?")
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=fake_llm_returning("То як справи, <прізвисько>?"))
    assert r.status == "done" and r.uk == f"То як справи, {NICK}?"


def test_stand_in_without_en_tag_is_still_rejected(tmp_path):
    e = Entry("Mail", "f", "l", "How goes it?", "Как делишки?")
    r = translate_entry(e, _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("Як справи, <прізвисько>?"))
    assert r.status == "failed"


def test_en_only_insertion_used_once(tmp_path):
    e = Entry("Mail", "f", "l", f"Hi, {NICK}!", "Привет!")
    r = translate_entry(e, _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("Привіт, <прізвисько>, <прізвисько>!"))
    assert r.status == "failed"


def test_en_insertion_with_ru_counterpart_is_not_extra():
    from acnhua.checks import en_extras
    assert en_extras("Hi, {110.5}!", "Привет, {50.3}{110.6}!") == []
    assert [str(t) for t in en_extras("Hi, {110.5}!", "Привет!")] == ["{110.5}"]


def test_ru_insertion_written_as_stand_in_markup_mode(tmp_path):
    e = Entry("Mail", "f", "l", f"{COLOR}Hi{COLOR}, {{110.6}}!", f"{COLOR}Привет{COLOR}, {{110.6}}!")
    r = translate_entry(e, _cfg(tmp_path), {}, [],
                        llm=fake_llm_returning("[[0]]Привіт[[1]], <прізвисько>!"))
    assert r.status == "done" and r.uk == f"{COLOR}Привіт{COLOR}, {{110.6}}!"


def test_ru_insertion_written_as_stand_in_plain_mode():
    from acnhua.translate import _attempt
    e = Entry("Mail", "f", "l", "Thanks, {110.6}, see you!", "Спасибо, увидимся, {110.6}!")
    uk, errs = _attempt(e, None, "Дякую, <прізвисько>, до зустрічі!", True)
    assert errs == [] and uk == "Дякую, {110.6}, до зустрічі!"


def test_word_the_reviewer_named_gets_another_attempt(tmp_path):
    from acnhua.db import Row
    llm = fake_llm_returning("Щелкай скільки треба!", "Клацай скільки треба!")
    row = Row(1, "TalkSNpc", "a", "1", "Snap away!", "Щелкай сколько влезет!", "pending", 0,
              review="русизм — «щелкай» is a Russian verb")
    r = translate_entry(row, _cfg(tmp_path), {}, [], llm=llm)
    assert r.uk == "Клацай скільки треба!" and "review_word" in llm.calls[1]["user"]
    assert "Щелкай скільки" not in llm.calls[0]["user"]       # no previous translation shown


def test_prompt_echo_is_rejected():
    from acnhua.checks import hard_errors
    assert "prompt_echo" in hard_errors("Добре. Рецензент забракував переклад", "Хорошо.")
    assert "prompt_echo" not in hard_errors("Добре.", "Хорошо.")


def test_review_note_hides_the_rejected_translation(tmp_path):
    from acnhua.db import StateDB
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("A", "f", "1", "Hi", "Привет")])
    db._con.execute("INSERT INTO reviews VALUES(1,1,'Привєт',0,'русизм — «Привєт»','x')")
    db._con.execute("INSERT INTO reviews VALUES(2,0,'Привіт',0,'теги','x')")
    assert db.review_note(1) == "русизм — «Привєт»"
    assert db.review_note(2) == "попередній переклад «Привіт» — теги"
    db.close()
