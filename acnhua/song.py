"""Kapp'n's songs (TalkSNpc kpp/Song): a {100.12} tag before every sung syllable.

The model cannot carry 30-40 such markers (it pads the line with repeats and Russian leftovers to
make room for them), so they are taken out before translating and put back in front of every
Ukrainian syllable afterwards."""
import re

from .tags import Tag, split_markup

SYLLABLE_TAG = "{100.12}"
_SONG_TAG = re.compile(r"\{100\.1\d\}")
_MIN_TAGS = 4
_VOWELS = set("аеєиіїоуюяАЕЄИІЇОУЮЯ")
_APOS = "'’ʼ"
_WORD = re.compile(rf"[^\W\d_](?:[^\W\d_]|[{_APOS}])*")


def is_song(ru: str) -> bool:
    return len(_SONG_TAG.findall(ru)) >= _MIN_TAGS


def strip_song(markup: str) -> str:
    return _SONG_TAG.sub("", markup)


def _syllable_starts(word: str) -> list:
    """Offsets in `word` where a sung syllable starts: the word start, then the consonant
    before every later vowel (с|ім'я → сі|м'я)."""
    vowels = [i for i, c in enumerate(word) if c in _VOWELS]
    starts = [0]
    for prev, v in zip(vowels, vowels[1:]):
        at = v
        if at - 1 > prev and word[at - 1] in _APOS:
            at -= 1
        if at - 1 > prev and word[at - 1] not in _VOWELS:
            at -= 1
        starts.append(at)
    return starts


def _tag_text(text: str) -> str:
    out, pos = [], 0
    for m in _WORD.finditer(text):
        out.append(text[pos:m.start()])
        word, cut = m.group(), 0
        for s in _syllable_starts(word):
            out.append(word[cut:s])
            out.append(SYLLABLE_TAG)
            cut = s
        out.append(word[cut:])
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def add_syllable_tags(markup: str) -> str:
    return "".join(_tag_text(p) if isinstance(p, str) else str(p) for p in split_markup(markup))
