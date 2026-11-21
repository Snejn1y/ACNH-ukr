from pathlib import Path

from acnhua.checks import (hard_errors, load_rusisms, normalize_apostrophes,
                           soft_flags, visible_text, line_limits)


def test_hard_russian_letters():
    assert "ru_letters" in hard_errors("Привет, это ты", "Привет")


def test_hard_prefix():
    for p in ["Переклад: Привіт", "Translation: hi", "Ukrainian: привіт"]:
        assert "prefix" in hard_errors(p, "Привет")


def test_hard_empty():
    assert "empty" in hard_errors("   ", "Привет")
    assert "empty" in hard_errors("", "Привет")


def test_hard_wrapping_quotes():
    assert "wrapping_quotes" in hard_errors("«Привіт»", "Привет")
    assert "wrapping_quotes" in hard_errors('"Привіт"', "Привет")
    assert hard_errors("«Привіт»", "«Привет»") == []


def test_hard_clean():
    assert hard_errors("Привіт [[0]] {1:а|б}", "Привет [[0]] {1:а|б}") == []


def test_hard_control_chars():
    assert "control_char" in hard_errors("При\x00віт", "Привет")
    assert "control_char" in hard_errors("При\x07віт", "Привет")
    assert "control_char" in hard_errors("При\tвіт", "Привет")
    assert hard_errors("При\nвіт", "Привет") == []


def test_hard_stray_brackets():
    for bad in ["При[віт", "При]віт", "При|віт", "При [[0]] [ віт"]:
        assert "stray_bracket" in hard_errors(bad, "Привет [[0]]"), bad
    assert hard_errors("Ось [[0]] і {1:а|б}", "Привет [[0]] {1:а|б}") == []
    assert hard_errors("a|b", "a|b") == []


def test_normalize_apostrophes():
    assert normalize_apostrophes("м’ясо мʼята м'ята") == "м'ясо м'ята м'ята"


def test_soft_rusism():
    rus = [r"прийня\w* участь"]
    assert soft_flags("I took part in the event", "Я прийняв участь", rus) == [r"rusism:прийня\w* участь"]
    assert soft_flags("I took part in the event", "Я взяв участь", rus) == []
    assert soft_flags("I took part in the event", "Я наприйняв участь", rus) == []   # word boundary


def test_soft_latin_allowed_if_in_en():
    assert soft_flags("a DIY recipe for you", "рецепт DIY", []) == []
    assert soft_flags("a recipe for you", "рецепт DIY", []) == ["latin:DIY"]
    assert soft_flags("a recipe for you", "рецепт {40.2:00cd0000}ok", []) == ["latin:ok"]   # tag hex ignored
    assert soft_flags("a recipe for you", "рецепт {40.2:00cd0000}", []) == []


def test_soft_too_long():
    assert "too_long" in soft_flags("hi there", "аааа\nбббб\nвввв", [])
    assert "too_long" in soft_flags("hi there", "абвгдежзиклмн", [])
    assert "too_long" not in soft_flags("hi there", "ааа ббб", [])


def test_visible_text():
    assert visible_text("{40.2:00cd0000}аб{/40.2}в") == "абв"
    assert visible_text("Я{50.6:000002003004}") == "Яа"   # longest variant of ["", "а"]
    assert visible_text("a\nb{0.4}c") == "a\nbc"


def test_line_limits_pages():
    en = "abcd efgh\nij{0.4}klm\nn\no"
    ru = "ab"
    assert line_limits(en, ru) == (9, 3)
    assert line_limits("a", "abcdef\nx") == (6, 2)


def test_load_rusisms(tmp_path):
    p = tmp_path / "r.txt"
    p.write_text("# c\n\nна протязі\nприйня\\w* участь\n", encoding="utf-8")
    assert load_rusisms(p) == ["на протязі", r"прийня\w* участь"]


def test_real_rusisms_file_compiles():
    import re
    from pathlib import Path
    lines = load_rusisms(Path(__file__).resolve().parent.parent / "rusisms.txt")
    assert len(lines) >= 25 and "любий" not in lines
    for r in lines:
        re.compile(r)


def test_soft_too_long_uses_ru_limits():
    en = "hi there"
    uk = "ааааа ббббб"
    assert "too_long" in soft_flags(en, uk, [])
    assert "too_long" not in soft_flags(en, uk, [], ru="ааааааа бббббб")


def test_soft_rusism_brati_ok_prymaty_flagged():
    rus = load_rusisms(Path(__file__).resolve().parent.parent / "rusisms.txt")
    en = "I took part in the event now"
    assert not [f for f in soft_flags(en, "Я брала участь", rus) if f.startswith("rusism")]
    assert any(f.startswith("rusism") for f in soft_flags(en, "приймати участь", rus))


def test_hard_stand_in_leak():
    assert "stand_in" in hard_errors("Тобі треба <число> контролери", "Нужно [[0]] контроллера")
    assert "stand_in" not in hard_errors("Тобі треба [[0]] контролери", "Нужно [[0]] контроллера")
    # model-invented variants of a stand-in are caught too
    for bad in ["Тобі треба <Число> контролери", "Привіт, <ім'я персонажа>!", "Ось <предмет >."]:
        assert "stand_in" in hard_errors(bad, "Привет [[0]]"), bad
    assert "stand_in" not in hard_errors("Стрілка <- сюди, 2 < 3 > 1", "Стрелка")   # no Cyrillic inside
    assert "stand_in" not in hard_errors("<" + "а" * 31 + ">", "x")                # longer than 30


def test_prompt_en_stand_ins():
    from acnhua.checks import prompt_en
    assert prompt_en("You will need {90.0:0000} controllers.") == "You will need <число> controllers."
    assert prompt_en("Dear {115.0:00cd},") == "Dear <ім'я>,"
    assert prompt_en("Hi, {110.1}{110.0}") == "Hi, <ім'я гравця>…"
    assert prompt_en("A {0.3:0100}{125.0:0000}{0.3:ffff}!{10.2}") == "A <предмет>!"


def test_hard_ru_copy():
    ru = "[[0]]Все ясно![[1]] Положись на меня.[[2]]"
    assert "ru_copy" in hard_errors(ru, ru)                       # template returned unchanged
    assert "ru_copy" in hard_errors("[[0]]Все ясно! Положись на меня[[1]][[2]]", ru)
    assert "ru_copy" not in hard_errors("[[0]]Усе ясно![[1]] Поклади це на мене.[[2]]", ru)
    assert "ru_copy" not in hard_errors("Так, добре!", "Да, хорошо!")   # no і but not RU words
    assert "ru_copy" not in hard_errors("Ок", "Ок")                      # too short to judge
    # a copied Russian sentence with >=3 distinct 3+-letter words and no ыэъё is still caught
    ru2 = "Посмотри, как все получится завтра."
    assert "ru_copy" in hard_errors(ru2, ru2)


def test_hard_ru_copy_interjections_not_flagged():
    """Repeated interjections are identical in UK and RU: never a ru_copy."""
    for t in ["Ха-ха-ха!", "Ой-ой-ой!", "Ну-ну-ну...", "Ага, ага, ага!", "Хм-м-м...",
              "Так-так-так!", "Ла-ла-ла!", "[[0]]Ха-ха-ха![[1]]"]:
        assert "ru_copy" not in hard_errors(t, t), t
    assert "ru_copy" not in hard_errors("Ого, ого, ого!", "Ого-го!")


# ---------------------------------------------------------------- character whitelist (final review #9)

def test_bad_char_with_injected_charset():
    from acnhua.checks import bad_chars
    cs = frozenset("Привіт, !а")
    assert hard_errors("Привіт, [[0]] {1:|а}!", "x", cs) == []
    assert "bad_char:U+1F600" in hard_errors("Привіт 😀", "x", cs)
    assert "bad_char:U+4F60" in hard_errors("Привіт 你", "x", cs)
    assert "bad_char:U+D83D" in hard_errors("Привіт \ud83d", "x", cs)
    assert bad_chars("П{0:|ж}", cs) == ["ж"]          # variant bodies are checked too
    assert hard_errors("Привіт 😀", "x") == []         # no charset: check off


def test_corpus_charset_and_cache(tmp_path):
    import json
    from acnhua.checks import charset_path, corpus_charset, load_charset
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    cs = corpus_charset(["Hi{0.3:0500}!", "Я{50.6:000002003004}", "日本語　x", "\ud83d"])
    assert set("Hi!Яа") <= cs and set("іїєґІЇЄҐ'") <= cs
    assert not {"0", ".", ":", "{"} & cs                # tag syntax is not text
    assert not set("日本語　\ud83d") & cs
    db_path = tmp_path / "state" / "t.db"
    db = StateDB(db_path)
    db.upsert_entries([Entry("A", "f", "l", "Hello", "Привет")])
    db.close()
    cs = load_charset(db_path)
    assert set("HeloПривет") <= cs and "і" in cs and "z" not in cs
    assert set(map(chr, json.loads(charset_path(db_path).read_text()))) == cs


def test_soft_tags_reordered():
    ru = "Раз{10.2} два{20.1:0300} три"
    assert "tags_reordered" in soft_flags("a b c", "Один{20.1:0300} два{10.2} три", [], ru=ru)
    assert "tags_reordered" not in soft_flags("a b c", "Один{10.2} два{20.1:0300} три", [], ru=ru)


def test_normalize_quotes():
    from acnhua.checks import normalize_quotes
    assert normalize_quotes("Він сказав „так“.") == "Він сказав «так»."
    assert normalize_quotes("“Привіт”, — мовив") == "«Привіт», — мовив"
    assert normalize_quotes("x “a” y") == "x «a» y"
    assert normalize_quotes("[[0]]“a”[[1]]") == "[[0]]«a»[[1]]"     # ambiguous: alternate
    assert normalize_quotes("‘м’ята’") == "'м'ята'"


def test_charset_cache_corrupt_or_small_is_rebuilt(tmp_path):
    import json
    from acnhua.checks import CHARSET_MIN, charset_path, load_charset
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    db_path = tmp_path / "state" / "t.db"
    db = StateDB(db_path)
    db.upsert_entries([Entry("A", "f", "l", "Hello", "Привет")])
    db.close()
    p = charset_path(db_path)
    full = load_charset(db_path)
    for bad in ["", "[1, 2", "{}", "[122]", "[-5]", "null"]:
        p.write_text(bad, encoding="utf-8")
        assert load_charset(db_path) == full, bad
        assert set(map(chr, json.loads(p.read_text(encoding="utf-8")))) == full
    assert not p.with_name(p.name + ".tmp").exists()               # atomic write cleaned up
    big = list(range(0x400, 0x400 + CHARSET_MIN))
    p.write_text(json.dumps(big), encoding="utf-8")                # sane cache is used as is
    assert load_charset(db_path) == frozenset(map(chr, big))


def test_charset_without_db_clear_message(tmp_path):
    import pytest
    from acnhua.checks import load_charset
    with pytest.raises(RuntimeError, match="init"):
        load_charset(tmp_path / "missing.db")


def test_charset_tmp_removed_on_write_failure(tmp_path, monkeypatch):
    import os
    import pytest
    from acnhua import checks
    from acnhua.corpus import Entry
    from acnhua.db import StateDB
    db_path = tmp_path / "state" / "t.db"
    db = StateDB(db_path)
    db.upsert_entries([Entry("A", "f", "l", "Hello", "Привет")])
    db.close()

    def boom(*a):
        raise OSError("disk full")
    monkeypatch.setattr(checks.os, "replace", boom)
    with pytest.raises(OSError):
        checks.build_charset(db_path)
    assert not list(db_path.parent.glob("*.tmp"))
    assert os.path.exists(db_path)


def test_latin_missing():
    from acnhua.checks import latin_missing
    en, ru = "A gift from Zibzab Co. and LEGO", "Подарок от Zibzab Co. и LEGO"
    assert latin_missing(en, ru, "Подарунок від Zibzab Co. і LEGO") == []
    assert latin_missing(en, ru, "Подарунок від Зібзаб Co. і Лего") == ["Zibzab", "LEGO"]
    assert latin_missing(en, ru, "Подарунок від Zibzab Co. і Lego") == ["LEGO"]   # case kept
    assert latin_missing("Mario hat", "кепка Марио", "кепка Маріо") == []    # RU wrote it out
    # Latin look-alikes typed for Cyrillic in RU are not brands
    assert latin_missing("And if you do", "A если поймаешь", "А якщо підхопиш") == []
    assert latin_missing("K.K. Slider", "K. K. Слайдер", "К.К. Слайдер") == []
