from pathlib import Path

from acnhua.config import Config, Ollama, Paths, Pilot
from acnhua.corpus import Entry
from acnhua.db import StateDB
from acnhua.series import (SeriesEntry, candidates, init_series, load_series, propose_series,
                           save_series, series_glossary)


def _db(tmp_path, names):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("String", f"Item/STR_ItemName_00_Ftr", f"i{n}", en, ru)
                       for n, (en, ru) in enumerate(names)])
    db.close()
    return tmp_path / "t.db"


ITEMS = [("{50.0:010000cd}frostfern bed", "кровать"), ("frostfern lamp", "лампа"),
         ("frostfern chair", "стул"), ("Frostfern table", "стол"),
         ("white bed", "белая кровать"), ("white lamp", "белая лампа"), ("white chair", "x"),
         ("glimmer moss bed", "a"), ("glimmer moss lamp", "b"), ("glimmer moss rug", "c"),
         ("glimmer cup", "d"),
         ("zap & zing bed", "e"), ("zap & zing lamp", "f"), ("zap & zing rug", "g"),
         ("lonely word", "h")]


def test_candidates(tmp_path):
    got = {c.term: c for c in candidates(_db(tmp_path, ITEMS))}
    assert got["frostfern"].count == 4                       # case-insensitive, markup stripped
    assert "white" not in got                                # colours are left to the model
    assert "glimmer moss" in got and "glimmer" not in got    # the longer prefix covers it
    assert "zap & zing" in got and "zap" not in got and "zap &" not in got
    assert "lonely" not in got                               # fewer than 3 names
    c = got["frostfern"]
    assert c.examples.count(";") == 2 and "кровать" in c.ru
    assert not c.chosen and c.use and not c.reviewed


def test_tsv_roundtrip_and_init_keeps_owner_work(tmp_path):
    path = tmp_path / "series.tsv"
    e = SeriesEntry("frostfern", 4, "a; b; c", "x; y", "морозний", "із морозу", False, True)
    save_series(path, [e])
    assert load_series(path) == [e]
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    init_series(_db(tmp_path, ITEMS), path, exclude={"zap & zing"})
    got = {s.term: s for s in load_series(path)}
    assert "zap & zing" not in got
    assert got["frostfern"].chosen == "із морозу" and got["frostfern"].use is False
    assert "glimmer moss" in got


class FakeLlm:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, url, model, system, user, temperature, timeout):
        self.calls.append(user)
        return self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]


def _cfg(tmp_path):
    return Config(Paths(Path("romfs"), tmp_path / "t.db", tmp_path / "mod", tmp_path / "g.txt",
                        tmp_path / "o.tsv", tmp_path / "r.txt"),
                  Ollama("http://127.0.0.1:1/v1", 5, "lapa-iq4", "lapa", [0.2]), Pilot(["A"], []))


def test_propose_fills_only_empty_and_checks(tmp_path):
    path = tmp_path / "series.tsv"
    save_series(path, [SeriesEntry("frostfern", 4, "a; b; c", "x", "", "", True, False),
                       SeriesEntry("glimmer moss", 3, "a; b; c", "x", "", "", True, False),
                       SeriesEntry("zap & zing", 3, "a", "x", "", "", True, False),
                       SeriesEntry("done", 3, "a", "x", "уже", "уже", True, True)])
    llm = FakeLlm("із морозної папороті", "мерехтливий мох ы", "Частина: zap & zing")
    left = propose_series(_cfg(tmp_path), path, llm=llm)
    got = {s.term: s for s in load_series(path)}
    assert got["frostfern"].proposal == got["frostfern"].chosen == "із морозної папороті"
    assert got["glimmer moss"].chosen == ""                  # russian letter: rejected
    assert got["zap & zing"].chosen == ""
    assert got["done"].chosen == "уже" and len(llm.calls) == 3
    assert "frostfern" in llm.calls[0] and left == 2


def test_series_glossary(tmp_path):
    path = tmp_path / "series.tsv"
    save_series(path, [SeriesEntry("frostfern", 4, "", "", "", "із морозу", True, False),
                       SeriesEntry("glimmer", 3, "", "", "", "мерехтливий", False, True),
                       SeriesEntry("zap", 3, "", "", "", "", True, False)])
    assert series_glossary(path) == {"frostfern": "із морозу"}
    assert series_glossary(tmp_path / "missing.tsv") == {}


def test_propose_keeps_brand_in_latin(tmp_path):
    path = tmp_path / "series.tsv"
    save_series(path, [SeriesEntry("zap co.", 3, "a", "x", "", "", True, False),
                       SeriesEntry("frost", 3, "a", "x", "", "", True, False)])
    propose_series(_cfg(tmp_path), path, llm=FakeLlm("Zap Co.", "Frost Bed"))
    got = {s.term: s.chosen for s in load_series(path)}
    assert got == {"zap co.": "Zap Co.", "frost": ""}     # Latin only when it is the term itself


def test_save_waits_out_a_reader(tmp_path, monkeypatch):
    import os
    from acnhua import names
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(a, b)
    monkeypatch.setattr(names.os, "replace", flaky)
    monkeypatch.setattr(names.time, "sleep", lambda s: None)
    save_series(tmp_path / "s.tsv", [SeriesEntry("a", 3, "", "", "", "", True, False)])
    assert len(calls) == 3 and load_series(tmp_path / "s.tsv")[0].term == "a"
