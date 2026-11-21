from acnhua.phrase import build_phrase_markup, is_phrase_row, parse_forms
from acnhua.tags import Tag, decode_variants, encode_variants, split_markup, variant_forms

T4 = str(encode_variants(50, 22, "", ["а", "у", "е", "и"]))
M4 = str(encode_variants(50, 22, "", ["", "", "у", "а"]))
G2 = str(encode_variants(50, 6, "", ["", "а"]))


def test_is_phrase_row():
    assert is_phrase_row("{50.0:020000cd}полк" + T4 + " для книг")
    assert is_phrase_row("полк" + T4)
    assert is_phrase_row("{50.0:010000cd}стол" + M4 + " и стул" + M4)
    assert not is_phrase_row("{50.0:010000cd}стол")                       # no case table
    assert not is_phrase_row("Я рад" + G2 + " видеть стол" + M4)           # other variant tag
    assert not is_phrase_row("{0.3:0100}{50.0:010000cd}стол" + M4)        # colour tags
    assert not is_phrase_row("стол" + M4 + " {50.0:010000cd}")            # 50.0 not first
    two = str(encode_variants(50, 22, "", ["", "а"]))
    assert not is_phrase_row("стол" + two)                                 # 2-slot table


def test_parse_forms():
    ok = parse_forms("ж: зелена шафа|зелену шафу|зеленій шафі|зеленої шафи", "зелена шафа")
    assert ok == ("ж", ["зелена шафа", "зелену шафу", "зеленій шафі", "зеленої шафи"])
    assert parse_forms("мн: штани|штани|штанам|штанів", "штани")[0] == "мн"
    # gender missing or unknown: None, forms still taken
    assert parse_forms("штани|штани|штанам|штанів", "штани") == \
        (None, ["штани", "штани", "штанам", "штанів"])
    assert isinstance(parse_forms("ж: шафа|шафу|шафі", "шафа"), str)              # 3 forms
    assert isinstance(parse_forms("ж: шафка|шафу|шафі|шафи", "шафа"), str)         # nom differs
    assert isinstance(parse_forms("ж: шафа|шафу|шафі|шафи для", "шафа"), str)      # word count
    assert isinstance(parse_forms("ж: шафа||шафі|шафи", "шафа"), str)               # empty form
    assert parse_forms("ж: Шафа|шафу|шафі|шафи\nпояснення", "Шафа")[1][0] == "Шафа"


def test_build_phrase_markup_word_tables_and_gender():
    ru = "{50.0:010000cd}торгов" + M4 + " автомат" + M4
    forms = ["зелена шафа для капелюхів", "зелену шафу для капелюхів",
             "зеленій шафі для капелюхів", "зеленої шафи для капелюхів"]
    uk = build_phrase_markup(ru, forms, "ж")
    parts = split_markup(uk)
    assert parts[0] == Tag(50, 0, "020000cd", False)          # gender from the Ukrainian name
    assert variant_forms(uk) == [("зелена", "зелену", "зеленій", "зеленої"),
                                 ("шафа", "шафу", "шафі", "шафи")]
    assert uk.endswith(" для капелюхів")
    tables = [p for p in parts if isinstance(p, Tag) and decode_variants(p)]
    assert all(decode_variants(t)[0] == "" and len(decode_variants(t)[1]) == 4 for t in tables)


def test_build_phrase_markup_keeps_ru_head_when_gender_unknown_or_brand():
    ru = "{50.0:010000cd}стол" + M4
    forms = ["стіл", "стіл", "столу", "стола"]
    assert build_phrase_markup(ru, forms, None).startswith("{50.0:010000cd}")
    brand = "{50.0:000103cd}Nook" + M4
    assert build_phrase_markup(brand, ["Нук", "Нук", "Нуку", "Нука"], "ч").startswith(
        "{50.0:000103cd}")
    assert build_phrase_markup("стол" + M4, forms, "ч") == "ст" + str(encode_variants(
        50, 22, "", ["іл", "іл", "олу", "ола"]))                   # no 50.0 in RU: none added


def test_build_phrase_markup_indeclinable_has_no_table():
    assert build_phrase_markup("{50.0:030000cd}кимоно" + M4, ["кімоно"] * 4, "с") == \
        "{50.0:030000cd}кімоно"


def test_gender_from_forms():
    from acnhua.phrase import gender_of
    assert gender_of(["зелена шафа", "зелену шафу", "зеленій шафі", "зеленої шафи"]) == "ж"
    assert gender_of(["рожевий дах", "рожевий дах", "рожевому даху", "рожевого даху"]) == "ч"
    assert gender_of(["червоні двері", "червоні двері", "червоним дверям", "червоних дверей"]) == "мн"
    assert gender_of(["штани", "штани", "штанам", "штанів"]) == "мн"
    assert gender_of(["дзеркало", "дзеркало", "дзеркалу", "дзеркала"]) == "с"
    assert gender_of(["форма медсестри", "форму медсестри", "формі медсестри", "форми медсестри"]) == "ж"
    assert gender_of(["кімоно"] * 4) is None                  # nothing declines: keep RU's


def test_parse_forms_rejects_far_forms_and_instrumental():
    assert parse_forms("старовинний таз|стародавній таз|стародавньому тазу|стародавнього тазу",
                       "старовинний таз").startswith("forms_stem")
    assert parse_forms("восьминіг|восьминога|восьмигові-бампери|восьминога",
                       "восьминіг").startswith("forms_words")
    assert parse_forms("восьминіг|восьминога|восьмиговібампери|восьминога",
                       "восьминіг").startswith("forms_stem")
    assert parse_forms("підставка|підставку|підставці|підставкою",
                       "підставка").startswith("forms_case")
    assert parse_forms("двері|двері|дверям|дверей", "двері") == (None, ["двері", "двері", "дверям", "дверей"])

    # -ею is also the accusative of -ея nouns, -ею in the dative is still the instrumental
    assert parse_forms("червона космея|червону космею|червоній космеї|червоної космеї",
                       "червона космея")[1][1] == "червону космею"
    assert parse_forms("космея|космею|космеєю|космеї", "космея").startswith("forms_case")

def test_hyphenated_words_decline_per_part():
    forms = ["капелюх-котелок", "капелюх-котелок", "капелюху-котелку", "капелюха-котелка"]
    assert parse_forms("|".join(forms), forms[0]) == (None, forms)
    uk = build_phrase_markup("{50.0:010000cd}котелок" + M4, forms, "ч")
    assert variant_forms(uk) == [("капелюх", "капелюх", "капелюху", "капелюха"),
                                 ("котелок", "котелок", "котелку", "котелка")]
    assert parse_forms("капелюх-котелок|капелюх котелок|капелюху-котелку|капелюха-котелка",
                       "капелюх-котелок").startswith("forms_words")


def test_first_letter_follows_ru():
    from acnhua.phrase import match_ru_case
    forms = ["Постер Скай", "Постер Скай", "Постеру Скай", "Постера Скай"]
    assert match_ru_case(forms, "постер Скай", ["Скай"]) == [f[0].lower() + f[1:] for f in forms]
    assert match_ru_case(["Скай-постер"] * 4, "постер Скай", ["Скай"]) == ["Скай-постер"] * 4
    assert match_ru_case(forms, "Постер", []) == forms           # RU capitalised: keep


def test_match_ru_case_keeps_abbreviations():
    from acnhua.phrase import match_ru_case
    assert match_ru_case(["DIY верстак"], "верстак", []) == ["DIY верстак"]
    assert match_ru_case(["Мила лампа"], "лампа", []) == ["мила лампа"]
