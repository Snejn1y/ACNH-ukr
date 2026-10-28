"""Character-name helpers: RU -> UK transliteration, case tables ({50.22}) of name strings.

English is the truth and Russian is raw material (see docs/tags.md for the tag layout).
"""
import re
from difflib import SequenceMatcher

from .tags import GRAMMAR_GROUP, Tag, common_prefix, decode_variants, encode_variants, \
    split_markup, word_stem

CASE_TABLE = 22     # group-50 type: nom|acc|dat|gen of the name itself
FOLLOWS_MIN = 0.55  # skeleton similarity from which RU is taken to spell the English name

_RU_VOWELS = "аеёиоуыэюя"
_UK_VOWELS = "аеєиіїоуюя"
_PLAIN = {"ы": "и", "э": "е"}

# the Ukrainian alphabet: А-Я/а-я without Ы Э Ъ (Ё lies outside the range), plus І Ї Є Ґ
UK_LETTERS = "".join(c for c in map(chr, range(ord("А"), ord("я") + 1))
                     if c not in "ЫыЭэЪъ") + "ІіЇїЄєҐґ"
_WORD_CHARS = set(UK_LETTERS + "'-")             # one word of a name, a case form
UK_NAME = re.compile(f"^[{UK_LETTERS}][{UK_LETTERS}'. -]*$")   # a whole name


def uk_word(text: str) -> bool:
    """Only Ukrainian letters, apostrophe and hyphen."""
    return bool(text) and all(c in _WORD_CHARS for c in text)


def uk_name(text: str) -> bool:
    """A whole name: Ukrainian letters, apostrophe, hyphen, dot and space; starts with a letter."""
    return bool(UK_NAME.match(text))


def _case(src: str, out: str) -> str:
    if len(out) < 2:
        return out.upper() if src.isupper() else out
    return out.capitalize() if src.isupper() else out


def ru_to_uk(text: str) -> str:
    """Letter-by-letter RU -> UK; no dictionary, no language knowledge."""
    out, prev, hard = [], "", False
    for ch in text:
        low = ch.lower()
        if low == "и":
            new = ("ї" if prev and prev in _RU_VOWELS + "ьъ'" else
                   "и" if prev and prev in "жчшщ" else "і")
        elif low in _PLAIN:
            new = _PLAIN[low]
        elif low == "ё":
            new = "ьо" if prev.isalpha() and prev not in _RU_VOWELS + "ь" else "йо"
        elif low == "ъ":
            new = "'"
        elif low == "е" and hard:
            new = "є"
        else:
            new = low
        hard = low == "ъ"
        prev = low
        out.append(_case(ch, new) if ch.isalpha() else new)
    return "".join(out)


# --- does RU keep the English character? ---

# (english, skeleton letter); S = any sibilant/affricate (с з ц дж ж ч ш щ), K = k g h х
_EN_DIGRAPHS = [("tch", "S"), ("sch", "S"), ("ch", "S"), ("sh", "S"), ("th", "t"), ("ph", "v"),
                ("kh", "K"), ("ck", "K"), ("qu", "Kv"), ("gh", ""), ("wh", "v")]
_EN_VOWELS = "aeiouy"
_EN_LETTER = {"b": "p", "d": "t", "f": "v", "s": "S", "z": "S", "q": "K", "j": "S", "k": "K", "h": "K"}
_RU_SKELETON = {"б": "p", "в": "v", "г": "K", "д": "t", "ж": "S", "з": "S", "к": "K", "л": "l",
                "м": "m", "н": "n", "п": "p", "р": "r", "с": "S", "т": "t", "ф": "v", "х": "K",
                "ц": "S", "ч": "S", "ш": "S", "щ": "S"}


def _squash(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


def _en_skeleton(en: str) -> str:
    s = re.sub(r"[^a-z]", "", en.lower())
    for src, dst in _EN_DIGRAPHS:
        s = s.replace(src, f"<{dst}>")
    out = []
    i = 0
    while i < len(s):
        c, nxt = s[i], s[i + 1] if i + 1 < len(s) else ""
        i += 1
        if c == "<":   # an already mapped digraph
            j = s.index(">", i)
            out.append(s[i:j])
            i = j + 1
        elif c in _EN_VOWELS:
            continue
        elif c == "c":
            out.append("S" if nxt and nxt in "eiy" else "K")
        elif c == "g":
            out.append("S" if nxt and nxt in "eiy" else "K")
        elif c == "x":
            out.append("KS")
        elif c == "w":
            if nxt and nxt in _EN_VOWELS:
                out.append("v")
        else:
            out.append(_EN_LETTER.get(c, c))
    return _squash("".join(out))


def _ru_skeleton(ru: str) -> str:
    s = ru.lower()
    out = []
    for i, c in enumerate(s):
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if c == "д" and nxt == "ж":
            continue                        # дж: the ж carries the S
        if c == "у":
            if nxt and nxt in _RU_VOWELS:   # Уи, Уэ: the English w
                out.append("v")
        elif c in _RU_SKELETON:
            out.append(_RU_SKELETON[c])
    return _squash("".join(out))


def ru_follows_en(en: str, ru_nom: str) -> bool:
    """False when RU renamed the character (consonant skeletons are too far apart)."""
    if en.casefold() == ru_nom.casefold():
        return True   # kept in Latin letters
    a, b = _en_skeleton(en), _ru_skeleton(ru_nom)
    if not a and not b:
        return True
    return SequenceMatcher(None, a, b).ratio() >= FOLLOWS_MIN


# --- RU markup ---

def _is_table(part) -> bool:
    return (isinstance(part, Tag) and part.group == GRAMMAR_GROUP and part.type == CASE_TABLE
            and decode_variants(part) is not None)


def ru_nominative(ru_markup: str) -> str:
    """Visible name with every case table replaced by its nominative variant."""
    out = []
    for part in split_markup(ru_markup):
        if isinstance(part, str):
            out.append(part)
        elif _is_table(part):
            out.append(decode_variants(part)[1][0])
    return "".join(out)


_RUN = re.compile(r"(?:[^\W\d_]|')+")   # a letter run: letters and apostrophes
_END_RUN = re.compile(r"(?:[^\W\d_]|')+$")


def ru_case_forms(ru_markup: str) -> list:
    """Per case table, the 4 full RU forms of the letter run before it (stem + variant)."""
    out, prev = [], ""
    for part in split_markup(ru_markup):
        if isinstance(part, str):
            prev = part
            continue
        if _is_table(part):
            m = _END_RUN.search(prev)
            out.append([(m.group(0) if m else "") + v for v in decode_variants(part)[1]])
        prev = ""
    return out


def table_units(ru_markup: str, name: str) -> list:
    """Per RU case table, the (start, end) span in `name` of the letter run it declines.

    Runs are counted from the end of the RU nominative and of `name`; None when `name` has no
    such run (or RU's table does not follow a letter run)."""
    seen, idx = "", []
    for part in split_markup(ru_markup):
        if isinstance(part, str):
            seen += part
        elif _is_table(part):
            m = _END_RUN.search(seen)
            idx.append(len(_RUN.findall(seen)) - 1 if m else None)
            seen += decode_variants(part)[1][0]
    n_ru = len(_RUN.findall(ru_nominative(ru_markup)))
    runs = [m.span() for m in _RUN.finditer(name)]
    out = []
    for i in idx:
        pos = len(runs) - (n_ru - i) if i is not None else -1
        out.append(runs[pos] if 0 <= pos < len(runs) else None)
    return out


def gender_from_ru(ru_markup: str) -> str:
    """m / f from the nominative ending of the first table, "" when unknown or no table."""
    for part in split_markup(ru_markup):
        if _is_table(part):
            nom = decode_variants(part)[1][0]
            return "m" if nom == "" else "f" if nom in ("а", "я") else ""
    return ""


def base_from(en: str, ru_markup: str) -> str:
    """UK spelling of the RU name, aligned to English: plain h -> Г, w + vowel -> В."""
    chars = list(ru_nominative(ru_markup))
    # only a plain English h makes RU Х a Г; ch/kh count as an Х sound only if RU has one for them
    sounds = [m.group(0) == "h" for m in re.finditer(r"[csptkg]h|h", en.lower())
              if m.group(0) not in ("sh", "th", "ph", "gh")]
    n_x = sum(c in "Хх" for c in chars)
    if n_x != len(sounds):
        sounds = [True] * sum(sounds)   # the digraphs are Ч etc. in RU: plain h's take the Х's
    ev = iter(sounds)
    for i, c in enumerate(chars):
        if c in "Хх" and next(ev, False):
            chars[i] = "Г" if c == "Х" else "г"
    w_left = en.lower().count("w")
    for i, c in enumerate(chars):
        if c in "Уу" and w_left and i + 1 < len(chars) and chars[i + 1].lower() in _RU_VOWELS:
            chars[i] = "В" if c == "У" else "в"
            w_left -= 1
    uk = ru_to_uk("".join(chars))
    return re.sub(r"([Гг])ь([юяєї])", r"\1'\2", uk)


# --- UK case tables ---

def _is_consonant(c: str) -> bool:
    return "Ѐ" <= c <= "ӿ" and c.lower() not in _UK_VOWELS + "йь"


def fallback_forms(word: str, gender: str, ru_forms: list) -> list:
    """Rule-based nom|acc|dat|gen of a UK name word; a placeholder until the model checks it."""
    if gender == "m" and word and _is_consonant(word[-1]):
        return [word, word + "а", word + "у", word + "а"]
    if word.endswith("а"):
        s = word[:-1]
        return [word, s + "у", s + "і", s + "и"]
    if word.endswith("я"):
        s = word[:-1]
        i = "ї" if s and s[-1].lower() in _UK_VOWELS else "і"   # -ія -> -ії, -ня -> -ні
        return [word, s + "ю", s + i, s + i]
    if len(ru_forms) != 4:
        return [word] * 4
    return [word] + [ru_to_uk(f) for f in ru_forms[1:]]


def forms_error(word: str, forms: list):
    """Short reason why `forms` cannot be the case table of `word`, None when fine."""
    if len(forms) != 4:
        return f"need 4 forms, got {len(forms)}"
    if forms[0] != word:
        return "the nominative differs from the name word"
    if not common_prefix(forms):
        return "the forms have no common beginning"
    for f in forms:
        if not uk_word(f):
            return f"bad characters in form {f!r}"
    return None


def build_name_markup(ru_markup: str, chosen: str, forms: list) -> str:
    """UK markup of `chosen`: RU's case tables go on the same letter runs, counted from the end."""
    tables = [p for p in split_markup(ru_markup) if _is_table(p)]
    if len(tables) != len(forms):
        raise ValueError(f"RU has {len(tables)} case tables, got {len(forms)} form groups")
    out = chosen
    spans = table_units(ru_markup, chosen)
    for (table, group, span) in sorted(zip(tables, forms, spans), key=lambda t: t[2] or (0, 0),
                                       reverse=True):
        if span is None:
            raise ValueError("fewer words than case tables")
        word = chosen[span[0]:span[1]]
        why = forms_error(word, group)
        if why:
            raise ValueError(f"{word}: {why}")
        stem = common_prefix(group)
        tag = str(encode_variants(GRAMMAR_GROUP, CASE_TABLE, decode_variants(table)[0],
                                  [f[len(stem):] for f in group]))
        out = out[:span[0]] + stem + tag + out[span[1]:]
    return out
