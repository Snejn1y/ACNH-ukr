"""Quality checks: hard errors on raw model text (pre-unmask), soft flags on final markup."""
import json
import os
import re
import sqlite3
from pathlib import Path

from .tags import Tag, decode_variants, split_markup, tags_reordered, variants_same_as_ru

PAGE_BREAK = "{0.4}"

_RU_ONLY = set("ыэъёЫЭЪЁ")
_PREFIX_RE = re.compile(r"^\s*(переклад|translation|ukrainian)\s*:", re.I)
_QUOTES = "\"'«»“”„‟`"
_PLACEHOLDER_RE = re.compile(r"\[\[[0-9]+\]\]|\{[0-9]+:[^{}]*\}")
_BRACKETS = "[]|"
_LATIN_RE = re.compile(r"[A-Za-z]+")

# Readable stand-ins for EN insertion/value tags in the prompt (tags vanish in visible_text).
ELLIPSIS = "…"            # {110.0} renders as an ellipsis in game text
_STAND_IN_110 = {1: "<ім'я гравця>", 5: "<прізвисько>", 6: "<прізвисько>",
                 8: "<назва острова>", 9: "<назва острова>", 33: "<назва острова>",
                 34: "<назва острова>"}
_STAND_IN_90 = {28: "<місяць>", 35: "<місяць>"}


def normalize_apostrophes(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'").replace("ʼ", "'")


_OPEN_AFTER = set(" \t\n\u00a0([«—–")
_CLOSE_BEFORE = set(" \t\n\u00a0)]».,!?;:…—–")


def normalize_quotes(text: str) -> str:
    """Typographic double quotes ” “ „ -> « » by position: opening at the start or after a
    space/opening bracket, closing at the end or before a space/punctuation, otherwise the
    opposite of the last quote; ‘ ’ ʼ -> ASCII '. Game text uses « » and the ASCII apostrophe."""
    text = normalize_apostrophes(text)
    out, is_open = [], False
    for i, c in enumerate(text):
        if c not in "”“„":
            out.append(c)
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if prev == "" or prev in _OPEN_AFTER:
            is_open = True
        elif nxt == "" or nxt in _CLOSE_BEFORE:
            is_open = False
        else:
            is_open = not is_open
        out.append("«" if is_open else "»")
    return "".join(out)


def _has_control(s: str) -> bool:
    return any(ord(c) < 0x20 and c != "\n" for c in s)


_CYR_WORD_RE = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґ']+")
_UK_ONLY = set("іїєґІЇЄҐ")
RU_COPY_MIN_WORDS = 3      # distinct words of >= RU_COPY_MIN_LEN letters
RU_COPY_MIN_LEN = 3
RU_COPY_SHARE = 0.9
_STAND_IN_RE = re.compile(r"<[^<>\n]{1,30}>")
# words of the prompt itself: an answer with them copied a part of the prompt (a reviewer's note)
_PROMPT_ECHO = ("Рецензент", "забракував", "Переклади так", "попередній переклад",
                "шаблон розмітки", "Глосарій", "Переклади лише")
_CYR_RE = re.compile(r"[А-Яа-яЁёІіЇїЄєҐґ]")


def _long_words(text: str) -> set:
    return {w.lower() for w in _CYR_WORD_RE.findall(text) if len(w.strip("'")) >= RU_COPY_MIN_LEN}


def _looks_like_ru_copy(text: str, ru_text: str) -> bool:
    """Model returned (almost) the Russian template: >=3 distinct words of 3+ letters, >=90% of
    them RU words, no Ukrainian-only letter. Russian without ыэъё otherwise passes every other
    check. Distinct long words only, so interjections shared by UK and RU (Ха-ха-ха!, Ага, ага!)
    are not flagged."""
    if any(c in _UK_ONLY for c in text):
        return False
    words = _long_words(text)
    if len(words) < RU_COPY_MIN_WORDS:
        return False
    ru_words = _long_words(ru_text)
    return len(words & ru_words) >= RU_COPY_SHARE * len(words)


def _has_stand_in(text: str) -> bool:
    """A `<…>` stand-in (exact or model-invented, e.g. <Число>) copied from the EN view."""
    return any(_CYR_RE.search(m.group()) for m in _STAND_IN_RE.finditer(text))


# ---------------------------------------------------------------- character whitelist

UK_EXTRA_CHARS = frozenset("іїєґІЇЄҐ'")
CHARSET_FILE = "charset.json"
# CJK, kana, Hangul, fullwidth forms and surrogates are excluded even though a few language-menu
# lines contain them: Ukrainian output never needs them, and a lone surrogate cannot be encoded.
_EXCLUDED_RANGES = ((0xD800, 0xDFFF), (0x2E80, 0x9FFF), (0xA960, 0xA97F), (0xAC00, 0xD7FF),
                    (0xF900, 0xFAFF), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF))


def _excluded(c: str) -> bool:
    o = ord(c)
    return any(lo <= o <= hi for lo, hi in _EXCLUDED_RANGES)


def corpus_charset(markups) -> frozenset:
    """Characters of the visible text (incl. variant bodies) of the given markup strings, plus the
    Ukrainian-only letters and the ASCII apostrophe, minus CJK/fullwidth/surrogates."""
    chars = set()
    for markup in markups:
        for part in split_markup(markup):
            if isinstance(part, str):
                chars.update(part)
            else:
                d = decode_variants(part)
                if d:
                    for v in d[1]:
                        chars.update(v)
    return frozenset(c for c in chars | UK_EXTRA_CHARS if not _excluded(c))


def charset_path(db_path) -> Path:
    return Path(db_path).with_name(CHARSET_FILE)


CHARSET_MIN = 100   # a sane cache has at least this many characters (else it is rebuilt)


def build_charset(db_path) -> frozenset:
    """Compute the whitelist from every EN/RU line in the DB (read-only) and cache it next to it
    (written atomically: tmp file + replace)."""
    if not Path(db_path).is_file():
        raise RuntimeError(f"cannot build the character whitelist: no database at {db_path} "
                           f"(run `python -E -m acnhua init` first)")
    con = sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)
    try:
        cs = corpus_charset(m for row in con.execute("SELECT en, ru FROM lines") for m in row)
    except sqlite3.Error as e:
        raise RuntimeError(f"cannot build the character whitelist from {db_path}: {e}") from e
    finally:
        con.close()
    p = charset_path(db_path)
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_text(json.dumps(sorted(map(ord, cs))), encoding="utf-8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)   # left only if the write or replace failed
    return cs


def _read_charset(p: Path):
    """Cached whitelist, or None if missing, unreadable, corrupt or implausibly small."""
    try:
        codes = json.loads(p.read_text(encoding="utf-8"))
        cs = frozenset(map(chr, codes)) if isinstance(codes, list) else None
    except (OSError, ValueError, TypeError, OverflowError):
        return None
    return cs if cs is not None and len(cs) >= CHARSET_MIN else None


def load_charset(db_path) -> frozenset:
    """Cached whitelist (state/charset.json, rebuilt by `init`); computed from the DB on first use
    or when the cache is corrupt, partial or empty."""
    cs = _read_charset(charset_path(db_path))
    return cs if cs is not None else build_charset(db_path)


def bad_chars(text: str, charset) -> list:
    """Sorted distinct characters of `text` outside `charset` (placeholder syntax excluded)."""
    def body(m):   # [[n]] -> "", {n:a|b} -> "ab" (variant text is checked too)
        s = m.group()
        return s[s.index(":") + 1:-1].replace("|", "") if s.startswith("{") else ""

    rest = _PLACEHOLDER_RE.sub(body, text)
    return sorted({c for c in rest if c not in charset and c != "\n"})


_LATIN_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9&'’-]*")
LATIN_MISSING = "latin_missing"
_LATIN_FREE = {"ok"}       # kept in RU, but "гаразд" is fine Ukrainian


def latin_missing(en: str, ru: str, uk: str) -> list:
    """Latin words that EN and RU both keep (brands, collaborations: "Nook Inc.", "LEGO",
    "Cinnamoroll") but the Ukrainian lost. Visible texts; case must stay. Single letters are
    skipped: RU has Latin look-alikes typed for Cyrillic ("A если", "K. K. Слайдер")."""
    en_words = {w.lower() for w in _LATIN_WORD.findall(en)} - _LATIN_FREE
    uk_words = set(_LATIN_WORD.findall(uk))
    return list(dict.fromkeys(w for w in _LATIN_WORD.findall(ru)
                              if len(w) > 1 and w.lower() in en_words and w not in uk_words))


def hard_errors(model_text: str, ru_masked_text: str, charset=None) -> list:
    """Hard errors of a raw model answer; `charset` (None = skip) is the allowed-character set."""
    errs = []
    if any(c in _RU_ONLY for c in model_text):
        errs.append("ru_letters")
    if not model_text.strip():
        errs.append("empty")
    if _PREFIX_RE.match(model_text):
        errs.append("prefix")
    t, r = model_text.strip(), ru_masked_text.strip()
    if len(t) >= 2 and t[0] in _QUOTES and t[-1] in _QUOTES and not (
            r and r[0] in _QUOTES and r[-1] in _QUOTES):
        errs.append("wrapping_quotes")
    if _has_control(model_text):
        errs.append("control_char")
    if _has_stand_in(model_text):
        errs.append("stand_in")
    if any(p in model_text and p not in ru_masked_text for p in _PROMPT_ECHO):
        errs.append("prompt_echo")
    rest = _PLACEHOLDER_RE.sub("", model_text)
    if _looks_like_ru_copy(rest, _PLACEHOLDER_RE.sub("", ru_masked_text)):
        errs.append("ru_copy")
    if any(c in rest for c in _BRACKETS) and not any(
            c in _PLACEHOLDER_RE.sub("", ru_masked_text) for c in _BRACKETS):
        errs.append("stray_bracket")
    if charset is not None:
        bad = bad_chars(model_text, charset)
        if bad:
            errs.append("bad_char:" + ",".join(f"U+{ord(c):04X}" for c in bad[:10]))
    return errs


def visible_text(markup: str) -> str:
    out = []
    for part in split_markup(markup):
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, Tag):
            d = decode_variants(part)
            if d:
                out.append(max(d[1], key=len))
    return "".join(out)


def stand_in(tag: Tag):
    """Readable stand-in for an insertion/value tag (None: tag is dropped from the EN view)."""
    if tag.closing:
        return None
    if tag.group == 90:
        return _STAND_IN_90.get(tag.type, "<число>")
    if tag.group == 110:
        return ELLIPSIS if tag.type == 0 else _STAND_IN_110.get(tag.type, "<назва>")
    if tag.group in (115, 150):
        return "<ім'я>"
    if tag.group == 125:
        return "<предмет>"
    if tag.group == 140:
        return "<назва>"
    return None


def en_extras(en: str, ru: str) -> list:
    """EN insertion tags (a name, nickname, number, item: the ones with a stand-in) that RU has no
    copy of. The model may keep their stand-in (it reads EN), which goes back to the EN tag: the
    game shows these tags in this very line in English."""
    from collections import Counter
    ru_tags = Counter(str(p) for p in split_markup(ru) if isinstance(p, Tag))
    # RU has its own tag with this stand-in ({110.6} for EN's {110.5}): its marker is the one
    ru_seen = {stand_in(p) for p in split_markup(ru) if isinstance(p, Tag)}
    out = []
    for p in split_markup(en):
        if not isinstance(p, Tag) or decode_variants(p):
            continue
        s = stand_in(p)
        if not s or s == ELLIPSIS or (s in ru_seen and not ru_tags[str(p)]):
            continue
        if ru_tags[str(p)]:
            ru_tags[str(p)] -= 1
            continue
        out.append(p)
    return out


def take_stand_ins(text: str, extras: list, token) -> tuple:
    """Replace the stand-ins of `extras` in `text` by token(j) (j-th used tag), each tag at most
    once; (text, used tags). Other stand-ins stay (hard_errors rejects them)."""
    left, used = list(extras), []

    def repl(m):
        for t in left:
            if stand_in(t) == m.group():
                left.remove(t)
                used.append(t)
                return token(len(used) - 1)
        return m.group()
    return _STAND_IN_RE.sub(repl, text), used


def prompt_en(markup: str) -> str:
    """EN text for the prompt: visible text with insertion tags shown as stand-ins."""
    out = []
    for part in split_markup(markup):
        if isinstance(part, str):
            out.append(part)
        else:
            d = decode_variants(part)
            if d:
                out.append(max(d[1], key=len))
            else:
                out.append(stand_in(part) or "")
    return "".join(out)


def line_limits(en: str, ru: str) -> tuple:
    """(max visible line length, max lines per page) over EN and RU; pages split by {0.4}."""
    max_len, max_lines = 1, 1
    for text in (en, ru):
        for page in text.split(PAGE_BREAK):
            lines = visible_text(page).split("\n")
            max_lines = max(max_lines, len(lines))
            max_len = max(max_len, *(len(l) for l in lines))
    return max_len, max_lines


def load_rusisms(path) -> list:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def soft_flags(en: str, uk_markup: str, rusisms: list, ru: str = "", limits=None,
               measure=len) -> list:
    """`limits`: (max line width, max lines per page) in `measure` units; default: the
    longest EN/RU line in characters (fit.py has the font-measured ones)."""
    flags = []
    text = visible_text(uk_markup)
    for rx in rusisms:
        if re.search(rf"(?<!\w)(?:{rx})(?!\w)", text, re.I):
            flags.append(f"rusism:{rx}")
    en_words = {w.lower() for w in _LATIN_RE.findall(visible_text(en))}
    seen = set()
    for w in _LATIN_RE.findall(text):
        if w.lower() not in en_words and w not in seen:
            seen.add(w)
            flags.append(f"latin:{w}")
    if ru and tags_reordered(ru, uk_markup):
        flags.append("tags_reordered")
    if ru and variants_same_as_ru(ru, uk_markup):
        flags.append("variants_same_as_ru")
    if overflows(uk_markup, limits or line_limits(en, ru), measure):
        flags.append(TOO_LONG)
    return flags


TOO_LONG = "too_long"


def overflows(uk_markup: str, limits, measure=len) -> bool:
    """A page with more lines than `limits` allows, or a line wider than it."""
    max_len, max_lines = limits
    for page in uk_markup.split(PAGE_BREAK):
        lines = visible_text(page).split("\n")
        if len(lines) > max_lines or any(measure(l) > max_len for l in lines):
            return True
    return False
