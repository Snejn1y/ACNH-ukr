import pytest

from acnhua.names_markup import (
    base_from, build_name_markup, fallback_forms, forms_error, gender_from_ru,
    ru_case_forms, ru_follows_en, ru_nominative, ru_to_uk)
from acnhua.tags import Tag, encode_variants

M = str(encode_variants(50, 22, "", ["", "а", "у", "а"]))      # masculine table
F = str(encode_variants(50, 22, "", ["а", "у", "е", "ы"]))     # feminine table

def test_ru_to_uk_letters():
    cases = {"Джуди": "Джуді", "Пинки": "Пінкі", "Зои": "Зої", "Антонио": "Антоніо",
             "Сирано": "Сірано", "Изабель": "Ізабель", "Стичес": "Стічес", "Си-Дже": "Сі-Дже",
             "Риз": "Різ", "Дейзи-Мей": "Дейзі-Мей", "Блезерс": "Блезерс", "Эрик": "Ерік",
             "Рыжик": "Рижик", "Тёма": "Тьома", "Объект": "Об'єкт"}
    for ru, uk in cases.items():
        assert ru_to_uk(ru) == uk

def test_ru_follows_en_detects_renames():
    renamed = [("Puddles", "Рената"), ("Sasha", "Геррит"), ("Violet", "Конга"),
               ("Penelope", "Адела"), ("Benjamin", "Бернардо"), ("Spork", "Крэкл")]
    same = [("Ace", "Эйс"), ("Gigi", "Джиджи"), ("Hugh", "Хью"), ("Alice", "Алиса"),
            ("Cesar", "Цезарь"), ("Rizzo", "Риццо"), ("Jacques", "Жак"), ("Willow", "Уиллоу"),
            ("Eugene", "Юджин"), ("Roswell", "Розуэлл"), ("Blathers", "Блезерс")]
    assert not any(ru_follows_en(e, r) for e, r in renamed)
    assert all(ru_follows_en(e, r) for e, r in same)

def test_base_from_english_aligned():
    assert base_from("Willow", "Уиллоу") == "Віллоу"
    assert base_from("Roswell", "Розуэлл") == "Розвелл"
    assert base_from("Hugh", "Хью") == "Г'ю"
    assert base_from("Harry", "Харри") == "Гаррі"
    assert base_from("Isabelle", "Изабель") == "Ізабель"
    assert base_from("Sherb", "Шерб") == "Шерб"          # sh, not h

def test_ru_nominative_and_forms():
    assert ru_nominative(f"Блезерс{M}") == "Блезерс"
    assert ru_nominative(f"Катрин{F}") == "Катрина"
    assert ru_nominative(f"Том{M} Нук{M}") == "Том Нук"
    assert ru_case_forms(f"Катрин{F}") == [["Катрина", "Катрину", "Катрине", "Катрины"]]
    assert ru_case_forms("Изабель") == []

def test_gender_from_ru():
    assert gender_from_ru(f"Блезерс{M}") == "m"
    assert gender_from_ru(f"Катрин{F}") == "f"
    assert gender_from_ru("Изабель") == ""

def test_fallback_forms():
    assert fallback_forms("Блезерс", "m", []) == ["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]
    assert fallback_forms("Катріна", "f", []) == ["Катріна", "Катріну", "Катріні", "Катріни"]
    assert fallback_forms("Соня", "f", []) == ["Соня", "Соню", "Соні", "Соні"]
    # after a vowel the soft stem takes ї
    assert fallback_forms("Олівія", "f", []) == ["Олівія", "Олівію", "Олівії", "Олівії"]
    assert fallback_forms("Фрея", "f", []) == ["Фрея", "Фрею", "Фреї", "Фреї"]
    # no rule fits: transliterated RU forms
    assert fallback_forms("Кузьо", "", ["Кузё", "Кузё", "Кузё", "Кузё"]) == ["Кузьо"] * 4

def test_forms_error():
    assert forms_error("Блезерс", ["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]) is None
    assert forms_error("Блезерс", ["Блезерс", "Блезерса", "Блезерсу"])            # 3 forms
    assert forms_error("Блезерс", ["Блезерза", "Блезерса", "Блезерсу", "Блезерса"])  # nom differs
    assert forms_error("Аб", ["Аб", "Ба", "Ва", "Га"])                                 # no common prefix
    assert forms_error("Блезерс", ["Блезерс", "Blezersa", "Блезерсу", "Блезерса"])   # Latin
    # Russian-only letters are not Ukrainian
    assert forms_error("Катріна", ["Катріна", "Катріну", "Катріні", "Катрины"])
    assert forms_error("Зі'в'яз", ["Зі'в'яз", "Зі'в'яза", "Зі'в'язу", "Зі'в'яза"]) is None

def test_build_name_markup_roundtrip():
    from acnhua.build_mod import override_valid
    ru = f"Катрин{F}"
    uk = build_name_markup(ru, "Катріна", [["Катріна", "Катріну", "Катріні", "Катріни"]])
    assert uk == "Катрін" + str(encode_variants(50, 22, "", ["а", "у", "і", "и"]))
    assert override_valid(ru, uk)
    assert build_name_markup("Изабель", "Ізабель", []) == "Ізабель"

def test_build_name_markup_two_tables_and_mismatch():
    ru = f"Том{M} Нук{M}"
    uk = build_name_markup(ru, "Том Нук", [["Том", "Тома", "Тому", "Тома"],
                                           ["Нук", "Нука", "Нуку", "Нука"]])
    assert uk == f"Том{M} Нук{M}"
    with pytest.raises(ValueError):
        build_name_markup(ru, "Нукус", [["Нукус"] * 4, ["Нукус"] * 4])   # fewer words than tables
    with pytest.raises(ValueError):
        build_name_markup(f"Блезерс{M}", "Блезерс", [])                   # table count mismatch

def test_base_from_h_alignment_with_digraphs():
    # ch is Ч in RU (no Х for it): the plain h still becomes Г
    assert base_from("Chuck Hal", "Чак Хал") == "Чак Гал"
    assert base_from("Hal Chuck", "Хал Чак") == "Гал Чак"
    # kh really is Х in RU: only the plain h turns into Г
    assert base_from("Khan Hal", "Хан Хал") == "Хан Гал"
    assert base_from("Hal Khan", "Хал Хан") == "Гал Хан"
    assert base_from("Bach", "Бах") == "Бах"


def test_build_name_markup_table_inside_whitespace_word():
    from acnhua.build_mod import override_valid
    ru = f"Варт{M}-мл."
    uk = build_name_markup(ru, "Варт-мл.", [["Варт", "Варта", "Варту", "Варта"]])
    assert uk == f"Варт{M}-мл." and override_valid(ru, uk)
    assert ru_case_forms(ru) == [["Варт", "Варта", "Варту", "Варта"]]
