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
    assert "Hello, " in user
    assert m.text in user
    assert "island = острів" in user
    assert "чол|жін" in system
    assert "гравець" in system
    assert "[[0]]" in system or "[[n]]" in system
    assert "Попередня спроба" not in user
    _, user2 = build_messages(e, m, {}, "bad count", False)
    assert "Попередня спроба мала помилку: bad count" in user2
    assert "Глосарій" not in user2


def test_variant_description_only_for_present_types():
    e = _entry()
    system, _ = build_messages(e, mask(e.ru), {}, None, False)
    assert "наз|знах|дав|род" not in system


def test_build_messages_plain_has_no_markup():
    e = _entry()
    system, user = build_messages(e, mask(e.ru), {}, None, True)
    assert "[[" not in system and "[[" not in user
    assert "{0:" not in user and "{0:" not in system


def test_chat_raises_unavailable():
    with pytest.raises(LlmUnavailable):
        chat("http://127.0.0.1:9/v1", "m", "s", "u", 0.2, 2)
