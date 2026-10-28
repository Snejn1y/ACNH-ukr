from pathlib import Path

from acnhua.config import Config, Ollama, Paths, Pilot
from acnhua.llm import LlmUnavailable
from acnhua.names import NameEntry, load_names, save_names
from acnhua.names_markup import fallback_forms
from acnhua.names_propose import (
    BASE_SYSTEM, FORMS_SYSTEM, PUN_SYSTEM, drop_echo_puns, one_line_chat, propose_all, propose_base, propose_forms, propose_pun)
from acnhua.tags import encode_variants

M = str(encode_variants(50, 22, "", ["", "а", "у", "а"]))


class FakeLlm:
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


def _cfg(tmp_path=Path(".")):
    return Config(
        Paths(Path("romfs/Message"), tmp_path / "t.db", tmp_path / "mod",
              tmp_path / "g.txt", tmp_path / "o.tsv", tmp_path / "r.txt"),
        Ollama("http://127.0.0.1:1/v1", 5, "lapa-iq4", "lapa", [0.2]),
        Pilot(["A"], []))


def _e(label="a", en="Blathers", base="Блезерс", ru="Блезерс", **kw):
    d = dict(key=f"Npc/STR_SNpcName|{label}", en=en, ru=ru, base=base, pun="", pun_reason="",
             chosen=base, source="base", forms=[], forms_by="fallback", gender="m",
             reviewed=False, attention="")
    d.update(kw)
    return NameEntry(**d)


def test_pun_none_and_name():
    cfg, e = _cfg(), _e()
    assert propose_pun(e, cfg, llm=FakeLlm("НЕМАЄ")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("Базікус — від «базікати», як blather")) == \
        ("Базікус", "від «базікати», як blather")
    assert propose_pun(e, cfg, llm=FakeLlm("Blatus — x")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm(" — просто")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("")) == ("-", "")
    llm = FakeLlm("НЕМАЄ")
    propose_pun(e, cfg, llm=llm)
    assert llm.calls[0]["model"] == "lapa-iq4" and llm.calls[0]["temperature"] == 0.3
    assert "Blathers" in llm.calls[0]["user"] and "Блезерс" in llm.calls[0]["user"]


def test_propose_base_answers():
    assert propose_base("Puddles", _cfg(), llm=FakeLlm("Падлз")) == "Падлз"
    assert propose_base("Puddles", _cfg(), llm=FakeLlm("Puddles")) is None
    assert propose_base("Puddles", _cfg(), llm=FakeLlm("")) is None


def test_propose_base_for_renamed(tmp_path):
    ru = f"Ренат{M}"
    e = _e("p", en="Puddles", base="", ru=ru, chosen="", gender="m",
           attention="ru_renamed: Ренат")
    path = tmp_path / "names.tsv"
    save_names(path, [e])
    res = propose_all(_cfg(tmp_path), path, llm=FakeLlm("Падлз", "НЕМАЄ", "Падлз|Падлза|Падлзу|Падлза"))
    got = load_names(path)[0]
    assert got.base == got.chosen == "Падлз" and got.source == "base"
    assert got.attention == "ru_renamed: Ренат"
    assert got.forms == [["Падлз", "Падлза", "Падлзу", "Падлза"]] and got.forms_by == "model"
    assert res["left"] == 0
    # Latin answer: stays empty, retried next run
    save_names(path, [e])
    llm = FakeLlm("Puddles")
    res = propose_all(_cfg(tmp_path), path, llm=llm)
    got = load_names(path)[0]
    assert got.base == "" and got.chosen == "" and len(llm.calls) == 1 and res["left"] == 1


def test_renamed_forms_recomputed_with_fallback(tmp_path):
    ru = f"Ренат{M}"
    e = _e("p", en="Puddles", base="", ru=ru, chosen="", attention="ru_renamed: Ренат")
    path = tmp_path / "names.tsv"
    save_names(path, [e])
    propose_all(_cfg(tmp_path), path, llm=FakeLlm("Падлз", "НЕМАЄ", "bad"))
    got = load_names(path)[0]
    assert got.forms == [fallback_forms("Падлз", "m", [])]
    assert got.forms_by == "fallback"
    assert got.attention.startswith("ru_renamed: Ренат; forms_fallback:")


def test_forms_model_ok():
    forms, att = propose_forms("Блезерс", "m", [], _cfg(),
                               llm=FakeLlm("Блезерс|Блезерса|Блезерсу|Блезерса"))
    assert forms == ["Блезерс", "Блезерса", "Блезерсу", "Блезерса"] and att == ""


def test_forms_fallback():
    forms, att = propose_forms("Блезерс", "m", [], _cfg(), llm=FakeLlm("Блезерс|Блезерса"))
    assert forms == fallback_forms("Блезерс", "m", [])
    assert att.startswith("forms_fallback:")


def _three(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [_e("a", en="Aa"), _e("b", en="Bb"), _e("c", en="Cc")])
    return path


def test_propose_all_resumes(tmp_path):
    path = _three(tmp_path)
    res = propose_all(_cfg(tmp_path), path, llm=FakeLlm("НЕМАЄ", KeyboardInterrupt()))
    es = load_names(path)
    assert [e.pun for e in es] == ["-", "", ""]
    assert res["left"] == 2
    llm = FakeLlm("Базікус — від x")
    res = propose_all(_cfg(tmp_path), path, llm=llm)
    assert len(llm.calls) == 2
    es = load_names(path)
    assert [e.pun for e in es] == ["-", "Базікус", "Базікус"]
    assert res == {"puns": 2, "forms": 0, "left": 0}
    llm = FakeLlm("НЕМАЄ")
    propose_all(_cfg(tmp_path), path, llm=llm)
    assert llm.calls == []


def test_forms_not_asked_again_after_fallback(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [_e("a", ru=f"Блезерс{M}", forms=[["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]],
                         pun="-")])
    propose_all(_cfg(tmp_path), path, llm=FakeLlm("junk"))
    e = load_names(path)[0]
    assert e.forms_by == "fallback" and e.attention.startswith("forms_fallback:")
    llm = FakeLlm("junk")
    propose_all(_cfg(tmp_path), path, llm=llm)
    assert llm.calls == []


def test_propose_all_skips_owner_and_reviewed(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [_e("a", source="owner"), _e("b", reviewed=True)])
    llm = FakeLlm("НЕМАЄ")
    res = propose_all(_cfg(tmp_path), path, llm=llm)
    assert llm.calls == [] and res["left"] == 0


def test_stops_on_unavailable(tmp_path):
    path = _three(tmp_path)
    llm = FakeLlm(LlmUnavailable("down"))
    res = propose_all(_cfg(tmp_path), path, llm=llm, sleep=lambda s: None)
    assert res["left"] == 3 and len(llm.calls) == 7


def test_prompts_have_no_real_names():
    for p in (PUN_SYSTEM, FORMS_SYSTEM, BASE_SYSTEM):
        for n in ("Blathers", "Isabelle", "Tom Nook", "Raymond", "Блезерс", "Ізабелла", "Раймонд"):
            assert n not in p


def test_pun_none_with_tail():
    cfg, e = _cfg(), _e()
    assert propose_pun(e, cfg, llm=FakeLlm("НЕМАЄ — бо це звичайне ім'я")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("Немає. Це звичайне ім'я")) == ("-", "")


def test_renamed_forms_fail_keeps_both_and_not_reasked(tmp_path):
    e = _e("p", ru=f"Блезерс{M}", forms=[["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]],
           pun="-", attention="ru_renamed: Рената")
    path = tmp_path / "names.tsv"
    save_names(path, [e])
    propose_all(_cfg(tmp_path), path, llm=FakeLlm("junk"))
    got = load_names(path)[0]
    assert "ru_renamed: Рената" in got.attention and "forms_fallback:" in got.attention
    llm = FakeLlm("junk")
    propose_all(_cfg(tmp_path), path, llm=llm)
    assert llm.calls == []


def test_base_and_pun_only_ukrainian_short_names():
    cfg, e = _cfg(), _e()
    assert propose_base("Puddles", cfg, llm=FakeLlm("Рыжик")) is None            # Russian ы
    assert propose_base("Puddles", cfg, llm=FakeLlm("Ѣлка")) is None
    assert propose_base("Puddles", cfg, llm=FakeLlm(
        "Це ім'я можна передати як Падлз українською")) is None                  # a sentence
    assert propose_base("Puddles", cfg, llm=FakeLlm("Падлз-" + "а" * 40)) is None  # too long
    assert propose_base("K.K.", cfg, llm=FakeLlm("К. К.")) == "К. К."
    assert propose_pun(e, cfg, llm=FakeLlm("Рыжик — від x")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("Немає гри слів")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("Тут є дуже довгий каламбур — x")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("Сер Базікус — x")) == ("Сер Базікус", "x")


class EditsFile(FakeLlm):
    """The page changes names.tsv while the model is thinking."""

    def __init__(self, path, edit, *answers):
        super().__init__(*answers)
        self.path, self.edit = path, edit

    def __call__(self, *a):
        es = load_names(self.path)
        self.edit(es)
        save_names(self.path, es)
        return super().__call__(*a)


def test_propose_all_keeps_changes_made_meanwhile(tmp_path):
    path = _three(tmp_path)

    def owner_reviews_c(es):
        es[2].chosen, es[2].source, es[2].reviewed = "Сісі", "owner", True
    propose_all(_cfg(tmp_path), path, llm=EditsFile(path, owner_reviews_c, "НЕМАЄ"))
    es = load_names(path)
    assert [e.pun for e in es[:2]] == ["-", "-"]
    assert (es[2].chosen, es[2].source, es[2].reviewed, es[2].pun) == ("Сісі", "owner", True, "")


def test_propose_all_drops_answer_for_entry_changed_meanwhile(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [_e("a", en="Aa")])

    def owner_renames_a(es):
        es[0].chosen, es[0].source = "Ейей", "owner"
    propose_all(_cfg(tmp_path), path, llm=EditsFile(path, owner_renames_a, "Базікус — x"))
    e = load_names(path)[0]
    assert (e.chosen, e.source, e.pun) == ("Ейей", "owner", "")


def test_pun_equal_to_the_transliteration_is_no_pun():
    cfg, e = _cfg(), _e()
    assert propose_pun(e, cfg, llm=FakeLlm("Блезерс — від «Блезерс»")) == ("-", "")
    assert propose_pun(e, cfg, llm=FakeLlm("блезерс")) == ("-", "")


def test_drop_echo_puns_clears_only_echoes(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [_e("a", pun="Блезерс", pun_reason="від «Блезерс»"),
                      _e("b", pun="Базікус", pun_reason="x"),
                      _e("c", pun="-")])
    assert drop_echo_puns(path) == 1
    got = {e.key[-1]: (e.pun, e.pun_reason) for e in load_names(path)}
    assert got == {"a": ("-", ""), "b": ("Базікус", "x"), "c": ("-", "")}
    assert drop_echo_puns(path) == 0


def test_name_calls_stop_at_the_first_line(monkeypatch):
    import acnhua.names_propose as np_mod
    seen = {}
    monkeypatch.setattr(np_mod, "chat", lambda *a, **kw: seen.update(kw) or "x")
    assert one_line_chat("u", "m", "s", "q", 0.3, 5) == "x"
    assert seen == {"stop": ["\n"]}
    for f in (np_mod.propose_base, np_mod.propose_pun, np_mod.propose_forms, np_mod.propose_all):
        assert f.__defaults__[0] is one_line_chat or one_line_chat in f.__defaults__
