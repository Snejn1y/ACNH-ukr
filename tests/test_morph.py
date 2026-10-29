import pytest

pytest.importorskip("pymorphy3")

from acnhua.morph import dictionary_forms, fix_forms, unknown_words  # noqa: E402


def test_wrong_case_forms_are_fixed():
    forms, fixed = fix_forms(["сукня для танго", "сукня для танго", "сукня для танго",
                              "сукні для танго"])
    assert forms == ["сукня для танго", "сукню для танго", "сукні для танго", "сукні для танго"]
    assert fixed == 2


def test_other_word_and_plural_are_fixed():
    forms, _ = fix_forms(["довга спідниця", "довгу спідницю", "довгій спідниці", "довгої спіднички"])
    assert forms[3] == "довгої спідниці"
    forms, _ = fix_forms(["восьминіг-бампер", "восьминога-бампер", "восьмигові-бампери",
                          "восьминога-бампери"])
    assert forms[2].startswith("восьминогові-") and forms[3] == "восьминога-бампера"
    assert forms[2].endswith(("-бамперові", "-бамперу"))


def test_correct_forms_stay():
    good = ["залізні обладунки", "залізні обладунки", "залізним обладункам", "залізних обладунків"]
    assert fix_forms(good) == (good, 0)
    good = ["червоний килим", "червоний килим", "червоному килиму", "червоного килима"]
    assert fix_forms(good) == (good, 0)
    good = ["постер Олафа", "постер Олафа", "постеру Олафа", "постера Олафа"]
    assert fix_forms(good) == (good, 0)


def test_unknown_words_are_trusted():
    good = ["аргайловий", "аргайловий", "аргайловому", "аргайлового"]
    assert fix_forms(good) == (good, 0)


def test_inanimate_adjective_accusative_is_nominative():
    forms, _ = fix_forms(["червоний килим", "червоного килим", "червоному килиму",
                          "червоного килима"])
    assert forms[1] == "червоний килим"


def test_capital_letter_kept():
    forms, _ = fix_forms(["Сукня", "Сукня", "Сукні", "Сукні"])
    assert forms[1] == "Сукню"


def test_dictionary_declines_head_noun_and_adjectives_only():
    f = dictionary_forms("килимок для йоги")
    assert f[0] == "килимок для йоги" and f[1] == "килимок для йоги" and f[3] == "килимка для йоги"
    assert f[2] in ("килимку для йоги", "килимкові для йоги")
    assert dictionary_forms("помаранчева камуфляжна стіна") == [
        "помаранчева камуфляжна стіна", "помаранчеву камуфляжну стіну",
        "помаранчевій камуфляжній стіні", "помаранчевої камуфляжної стіни"]
    assert dictionary_forms("сині гіацинти") == [
        "сині гіацинти", "сині гіацинти", "синім гіацинтам", "синіх гіацинтів"]
    assert dictionary_forms("постер Бенедикта")[3] == "постера Бенедикта"
    assert dictionary_forms("Сукня")[1] == "Сукню"


def test_dictionary_compound_prefix_and_inanimate_accusative():
    assert dictionary_forms("темно-коричневі двері") == [
        "темно-коричневі двері", "темно-коричневі двері", "темно-коричневим дверям",
        "темно-коричневих дверей"]
    assert dictionary_forms("червоний килим")[1] == "червоний килим"


def test_dictionary_disagreement_and_unknown():
    assert dictionary_forms("темно-коричнева двері")[:2] == [
        "темно-коричневі двері", "темно-коричневі двері"]          # adjective made to agree
    assert dictionary_forms("аргайловий килим") is None          # unknown adjective: model's turn
    assert dictionary_forms("кімоно") == ["кімоно"] * 4


def test_unknown_words():
    assert unknown_words("соломенна огорожа") == ["соломенна"]
    assert unknown_words("постер Олафа з LEGO") == []


def test_adjective_that_is_also_a_noun_is_not_the_head():
    assert dictionary_forms("золота вудка")[2] == "золотій вудці"
    assert dictionary_forms("сіра панельна обшивка")[3] == "сірої панельної обшивки"
    assert dictionary_forms("довгий кардиган з шенілу")[2].startswith("довгому кардиган")


def test_unknown_text_words():
    from acnhua.morph import unknown_text_words
    got = unknown_text_words("Значит, теперь ти вже тут! Брррр, вау. Блезерсом пишається Блезерс.",
                             names={"блезерс"})
    assert got == ["значит", "теперь"]
