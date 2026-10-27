"""Quality checks: hard errors on raw model text (pre-unmask), soft flags on final markup."""
import re
from pathlib import Path

from .tags import Tag, decode_variants, split_markup

PAGE_BREAK = "{0.4}"

_RU_ONLY = set("ыэъёЫЭЪЁ")
_PREFIX_RE = re.compile(r"^\s*(переклад|translation|ukrainian)\s*:", re.I)
_QUOTES = "\"'«»“”„‟`"
_PLACEHOLDER_RE = re.compile(r"\[\[[0-9]+\]\]|\{[0-9]+:[^{}]*\}")
_BRACKETS = "[]|"
_LATIN_RE = re.compile(r"[A-Za-z]+")


def normalize_apostrophes(text: str) -> str:
    return text.replace("’", "'").replace("ʼ", "'")


def _has_control(s: str) -> bool:
    return any(ord(c) < 0x20 and c != "\n" for c in s)


def hard_errors(model_text: str, ru_masked_text: str) -> list:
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
    rest = _PLACEHOLDER_RE.sub("", model_text)
    if any(c in rest for c in _BRACKETS) and not any(
            c in _PLACEHOLDER_RE.sub("", ru_masked_text) for c in _BRACKETS):
        errs.append("stray_bracket")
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


def soft_flags(en: str, uk_markup: str, rusisms: list, ru: str = "") -> list:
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
    max_len, max_lines = line_limits(en, ru)
    for page in uk_markup.split(PAGE_BREAK):
        lines = visible_text(page).split("\n")
        if len(lines) > max_lines or any(len(l) > max_len for l in lines):
            flags.append("too_long")
            break
    return flags
