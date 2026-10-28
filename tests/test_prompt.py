import pytest

from acnhua.corpus import Entry
from acnhua.llm import LlmUnavailable, chat
from acnhua.prompt import build_messages
from acnhua.tags import Tag, mask


def _entry():
    ru = f"Привет, {Tag(115, 0, '', False)}! {Tag(50, 6, '000002003004', False)} {Tag(125, 0, '0000', False)}"
    en = f"Hello, {Tag(115, 0, '', False)}!"
    return Entry("A", "f", "l", en, ru)


def test_build_messages_contains_parts():
    e = _entry()
    m = mask(e.ru)
    system, user = build_messages(e, m, {"island": "острів"}, None, False)
    assert "Hello, <ім'я>!" in user          # insertion shown as a stand-in, not deleted
    assert m.text in user
    assert user.index(m.text) < user.index("Hello, <ім'я>!")   # template first, then EN
    assert "У відповіді мають бути всі маркери: [[0]], {1:…}, [[2]]" in user
    assert "island = острів" in user
    assert "{1:…} — 2 форми, порядок чол|жін (стать гравця)" in system
    assert "[[0]] — підставляється значення (у EN показано як <ім'я>)" in system
    assert "[[2]] — підставляється значення (у EN показано як <предмет>)" in system
    assert "перепиши російський шаблон" in system
    assert "не взаємозамінні" in system
    assert "{n:форма1|форма2|…}" in system    # variants are shown as full word forms
    assert "{ } [ ] |" in system              # forbidden inside variants
    assert "ы, э, ъ, ё" in system and "не калькуй" in system
    assert "Попередня спроба" not in user
    _, user2 = build_messages(e, m, {}, "bad count", False)
    assert "Попередня спроба мала помилку: bad count" in user2
    assert "Глосарій" not in user2


def test_variant_description_only_for_present_types():
    e = _entry()
    system, user = build_messages(e, mask(e.ru), {}, None, False)
    assert "наз|знах|дав|род" not in system + user


def test_variant_rules_only_with_variant_tags():
    e = Entry("A", "f", "l", "Hi{10.2} there", "Привет{10.2} там")
    system, user = build_messages(e, mask(e.ru), {}, None, False)
    assert "Варіантні маркери" not in system
    assert "[[0]] — пауза в мовленні" in system


def test_variant_count_plural():
    from acnhua.prompt import _n_forms
    assert [_n_forms(k) for k in (1, 2, 3, 4, 5, 11, 12, 21, 22, 25)] == [
        "1 форма", "2 форми", "3 форми", "4 форми", "5 форм", "11 форм",
        "12 форм", "21 форма", "22 форми", "25 форм"]
    from acnhua.tags import encode_variants
    t4 = encode_variants(50, 24, "0e0000cd", ["ый", "ую", "ое", "ые"])
    system, _ = build_messages(Entry("A", "f", "l", "Hi", f"котор{t4}"), mask(f"котор{t4}"), {}, None, False)
    assert "{0:…} — 4 форми, порядок ч|ж|с|мн" in system


def test_legend_color_pair_and_ellipsis():
    e = Entry("A", "f", "l", "Go {0.3:0100}there{0.3:ffff}{110.0}",
              "Иди {0.3:0100}туда{0.3:ffff}{110.0}")
    system, user = build_messages(e, mask(e.ru), {}, None, False)
    assert "Go there…" in user
    assert "[[0]] — початок виділення кольором" in system
    assert "[[1]] — кінець виділення кольором" in system
    assert "[[2]] — три крапки" in system


def test_tagless_ru_uses_translation_prompt():
    e = Entry("A", "f", "l", "Hello!", "Привет!")
    system, user = build_messages(e, mask(e.ru), {}, None, False)
    assert "переклади англійську репліку" in system
    assert "шаблон" not in user
    assert user.index("Hello!") < user.index("Привет!")


def test_build_messages_plain_has_no_markup():
    e = _entry()
    system, user = build_messages(e, mask(e.ru), {}, None, True)
    assert "[[" not in system and "[[" not in user
    assert "{0:" not in user and "{0:" not in system
    assert "Hello, <ім'я>!" in user


def test_chat_raises_unavailable():
    with pytest.raises(LlmUnavailable):
        chat("http://127.0.0.1:9/v1", "m", "s", "u", 0.2, 2)


def test_retry_hint_readable():
    e = _entry()
    _, user = build_messages(e, mask(e.ru), {}, "ru_copy; [[0]] x0", False)
    assert "ru_copy (текст лишився російським" in user and "[[0]] x0" in user


def test_variant_guidance_full_forms():
    e = Entry("A", "f", "l", "I made it!", "Я смастерил{50.6:000002003004}!")
    m = mask(e.ru)
    system, user = build_messages(e, m, {}, None, False)
    assert "Я {0:смастерил|смастерила}!" in user          # full RU forms in the template
    assert "повне українське слово для КОЖНОЇ форми" in system
    assert "{0:зробив|зробила}" in system                 # synthetic illustration
    # no ending-based guidance any more
    for old in ("закінчення", "межа між основою", "основа перед маркером", "{n:|а}"):
        assert old not in system, old


def test_retry_hints_new_errors():
    e = _entry()
    err = ("{1:…} has an empty form — write the complete word for every form; bad_char:U+1F600; "
           "[[2]] closes before it opens — keep the RU order of start/end markers; "
           "{1:…} has 3 variants, expected 2")
    _, user = build_messages(e, mask(e.ru), {}, err, False)
    assert "порожня форма" in user
    assert "bad_char (недопустимі символи" in user and "[U+1F600]" in user
    assert "збережи порядок початок/кінець як у RU" in user
    assert "кількість форм у {n:…}" in user


def test_has_hint():
    from acnhua.prompt import has_hint
    assert has_hint("ru_letters") and has_hint("bad_char:U+1F600")
    assert has_hint("{0:…} has an empty form — write the complete word for every form")
    assert not has_hint("[[3]] x0")


def test_retry_hints_glued_and_space():
    from acnhua.tags import GLUED_BEFORE, SPACE_IN_FORM
    e = _entry()
    _, user = build_messages(e, mask(e.ru), {}, f"{{1:…}} {GLUED_BEFORE}; {{1:…}} {SPACE_IN_FORM}",
                             False)
    assert "нічого не приліплюй перед маркером" in user and "без пробілів" in user


def test_prompt_lists_names():
    e = _entry()
    m = mask(e.ru)
    line = "Блезерс (знах. Блезерса, дав. Блезерсу, род. Блезерса)"
    _, user = build_messages(e, m, {}, None, False, names={"Blathers": line})
    assert "Імена персонажів (якщо слово — ім'я персонажа, пиши саме так):" in user
    assert f"Blathers = {line}" in user
    _, user2 = build_messages(e, m, {}, None, False)
    assert "Імена персонажів" not in user2
