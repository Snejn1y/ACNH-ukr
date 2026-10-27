"""Tag splitting, group-50 grammar variants, and placeholder masking for the LLM.

See docs/tags.md for the meaning of each group-50 tag type.
"""
import re
import struct
from collections import Counter
from dataclasses import dataclass, field

from .formats.msbt import markup_to_raw

_TAG_RE = re.compile(r"\{(/?)(\d+)\.(\d+)(?::([0-9a-f]*))?\}")

GRAMMAR_GROUP = 50

# Head length in bytes before the variant list, per group-50 type. Fixed per type:
# brute-forcing it is wrong for 50.9 with head 0000, which also parses as an empty variant.
HEAD_LEN = {5: 0, 6: 0, 7: 0, 22: 0, 9: 2, 17: 4, 24: 4}

# Prompt label per type; the count of '|'-separated parts is the variant count.
VARIANT_LABELS = {
    5: "чол|жін",            # gender of the person in {115.0}
    6: "чол|жін",            # gender of the player
    7: "чол|жін",            # gender of the person in {115.1}
    9: "1|2-4|5+",           # plural form of the number in head byte 1
    17: "ч|ж|с",             # gender of the referenced name
    22: "наз|знах|дав|род",  # case table of the item name itself
    24: "ч|ж|с|мн",          # gender/number of the referenced name
}

_BAD_VARIANT_CHARS = set("{}[]|")

# unmask error suffix for an empty form where RU's full form is not empty; prompt.py maps it to a
# Ukrainian retry hint
EMPTY_FORM = "has an empty form — write the complete word for every form"
SPACE_IN_FORM = "has spaces at the edge of a form — forms are trimmed words"
GLUED_BEFORE = "has letters glued before it — write the whole word inside {n:…}, nothing before it"
TAG_ORDER_BROKEN = "closes before it opens"
COLOR_END = "ffff"   # {0.3:ffff} ends a colour run, any other {0.3:XXXX} starts one


@dataclass(frozen=True)
class Tag:
    group: int
    type: int
    params: str   # hex, "" if none
    closing: bool

    def __str__(self) -> str:
        if self.closing:
            return f"{{/{self.group}.{self.type}}}"
        if self.params:
            return f"{{{self.group}.{self.type}:{self.params}}}"
        return f"{{{self.group}.{self.type}}}"


@dataclass
class Masked:
    text: str
    slots: list
    # per slot: the RU word stem moved into the full forms of a variant tag ("" otherwise)
    stems: list = field(default_factory=list)

    def ru_forms(self, n: int):
        """RU full forms (stem + variant) of variant slot n, None for a non-variant slot."""
        d = decode_variants(self.slots[n])
        if not d:
            return None
        stem = self.stems[n] if n < len(self.stems) else ""
        return [stem + v for v in d[1]]


def split_markup(markup: str) -> list:
    out, pos = [], 0
    for m in _TAG_RE.finditer(markup):
        if m.start() > pos:
            out.append(markup[pos:m.start()])
        closing, g, t, hx = m.groups()
        out.append(Tag(int(g), int(t), hx or "", bool(closing)))
        pos = m.end()
    if pos < len(markup):
        out.append(markup[pos:])
    return out


def _ok_variant(s: str) -> bool:
    return all("Ѐ" <= c <= "ӿ" or (" " <= c <= "~" and c not in _BAD_VARIANT_CHARS)
               for c in s)


def decode_variants(tag: Tag):
    """(head_hex, variants) for a group-50 tag with >=2 variants, else None."""
    if tag.group != GRAMMAR_GROUP or tag.closing or tag.type not in HEAD_LEN:
        return None
    try:
        b = bytes.fromhex(tag.params)
    except ValueError:
        return None
    h = HEAD_LEN[tag.type]
    if len(b) < h:
        return None
    variants, i = [], h
    while i < len(b):
        if i + 2 > len(b):
            return None
        n = struct.unpack_from("<H", b, i)[0]
        i += 2
        if n % 2 or i + n > len(b):
            return None
        s = b[i:i + n].decode("utf-16-le", "surrogatepass")
        if not _ok_variant(s):
            return None
        variants.append(s)
        i += n
    if len(variants) < 2:
        return None
    head = b[:h].hex()
    if encode_variants(tag.group, tag.type, head, variants) != tag:
        return None
    return head, variants


def encode_variants(group: int, type: int, head_hex: str, variants: list) -> Tag:
    out = bytearray(bytes.fromhex(head_hex))
    for v in variants:
        enc = v.encode("utf-16-le")
        out += struct.pack("<H", len(enc)) + enc
    return Tag(group, type, out.hex(), False)


# the word part right before a variant tag: letters/apostrophes, hyphens only inside the word
_LETTER = "A-Za-z\u0400-\u04ff'"
_LETTER_RE = re.compile(rf"[{_LETTER}]")


def _is_letter(c: str) -> bool:
    return bool(_LETTER_RE.fullmatch(c))


def word_stem(text: str) -> str:
    """Maximal run of word letters at the very end of `text` ("" if it ends otherwise); a hyphen
    counts only between letters. Scans backwards, linear in the stem length."""
    i = len(text)
    while i > 0:
        if _is_letter(text[i - 1]):
            i -= 1
        elif text[i - 1] == "-" and i < len(text) and i > 1 and _is_letter(text[i - 2]):
            i -= 1
        else:
            break
    return text[i:]


def mask(ru_markup: str) -> Masked:
    """Tags -> [[n]]; variant tags -> {n:FORM1|FORM2|…} with full word forms: the RU stem right
    before the tag is moved into every form (stem + variant), so the model writes whole words."""
    text, slots, stems = [], [], []
    prev_text = False   # text[-1] is RU text (not a placeholder)
    for part in split_markup(ru_markup):
        prev_text, was_text = isinstance(part, str), prev_text
        if isinstance(part, str):
            text.append(part)
            continue
        n = len(slots)
        slots.append(part)
        d = decode_variants(part)
        if not d:
            stems.append("")
            text.append(f"[[{n}]]")
            continue
        stem = word_stem(text[-1]) if was_text else ""
        if stem:
            text[-1] = text[-1][:-len(stem)]
        stems.append(stem)
        text.append(f"{{{n}:{'|'.join(stem + v for v in d[1])}}}")
    return Masked("".join(text), slots, stems)


def common_prefix(forms: list) -> str:
    """Longest character-wise common prefix of all forms."""
    lo, hi = min(forms), max(forms)
    i = 0
    while i < len(lo) and lo[i] == hi[i]:
        i += 1
    return lo[:i]


def split_forms(forms: list, ru_stem: str, ru_variants: list) -> tuple:
    """(prefix, variants) for the model's full forms: the longest common prefix becomes plain text
    before the tag. Forms equal to RU's keep RU's own split (byte-identical round trip)."""
    if forms == [ru_stem + v for v in ru_variants]:
        return ru_stem, list(ru_variants)
    p = common_prefix(forms)
    return p, [f[len(p):] for f in forms]


_PH_RE = re.compile(r"\[\[([0-9]+)\]\]|\{([0-9]+):([^{}]*)\}")


def _order_violations(tags) -> list:
    """Indices of tags that end something not open: a colour end {0.3:ffff} with no colour run
    started, or a closing tag {/g.t} before an opener {g.t…} of the same group/type."""
    opened, color, bad = Counter(), False, []
    for i, t in enumerate(tags):
        if t.group == 0 and t.type == 3 and not t.closing:
            if t.params == COLOR_END:
                if not color:
                    bad.append(i)
                color = False
            else:
                color = True
        elif t.closing:
            k = (t.group, t.type)
            if opened[k]:
                opened[k] -= 1
            else:
                bad.append(i)
        else:
            opened[(t.group, t.type)] += 1
    return bad


def variant_forms(markup: str) -> list:
    """Full forms (word stem before the tag + each variant) of every variant tag in `markup`."""
    out, prev = [], ""
    for part in split_markup(markup):
        if isinstance(part, str):
            prev = part
            continue
        d = decode_variants(part)
        if d:
            stem = word_stem(prev)
            out.append(tuple(stem + v for v in d[1]))
        prev = ""
    return out


def variants_same_as_ru(ru_markup: str, uk_markup: str) -> bool:
    """Some variant tag of the translation has exactly RU's full forms (soft: RU word copied, or a
    name/word that is legitimately the same in both languages)."""
    ru = {f for f in variant_forms(ru_markup) if any(f)}
    return any(f in ru for f in variant_forms(uk_markup))


def non_variant_tags(markup: str) -> list:
    return [p for p in split_markup(markup) if isinstance(p, Tag) and not decode_variants(p)]


def tags_reordered(ru_markup: str, uk_markup: str) -> bool:
    """Non-variant tags appear in a different order than in RU (soft: pauses, effects moved)."""
    return non_variant_tags(uk_markup) != non_variant_tags(ru_markup)


def unmask(model_text: str, masked: Masked):
    """(markup, []) on success, (None, hard_errors) otherwise. Never raises on bad model text.

    A variant slot is written as full forms {n:FORM1|FORM2|…}; their longest common prefix
    becomes plain text right before the encoded tag and the remainders become the variants.
    """
    errors = []
    decoded = [decode_variants(t) for t in masked.slots]
    counts = [0] * len(masked.slots)
    out, pos, order = [], 0, []
    # variant slots that RU's own masked text has a letter right before (never, by construction:
    # mask moves the maximal stem into the forms; kept so an RU echo always round-trips)
    ru_glued = {int(r.group(2)) for r in _PH_RE.finditer(masked.text)
                if r.group(2) is not None and r.start() and _is_letter(masked.text[r.start() - 1])}
    for m in _PH_RE.finditer(model_text):
        out.append(model_text[pos:m.start()])
        pos = m.end()
        plain_n, var_n, body = m.groups()
        n = int(plain_n if plain_n is not None else var_n)
        token = f"[[{n}]]" if plain_n is not None else f"{{{n}:…}}"
        if n >= len(masked.slots):
            errors.append(f"{token}: no such placeholder")
            continue
        counts[n] += 1
        order.append(n)
        d = decoded[n]
        if plain_n is not None:
            if d:
                errors.append(f"[[{n}]] must be written as {{{n}:{'|'.join(masked.ru_forms(n))}}}")
                continue
            out.append(str(masked.slots[n]))
        else:
            if not d:
                errors.append(f"{{{n}:…}} must be written as [[{n}]]")
                continue
            forms = body.split("|")
            if len(forms) != len(d[1]):
                errors.append(f"{{{n}:…}} has {len(forms)} variants, expected {len(d[1])}")
                continue
            if not all(_ok_variant(f) for f in forms):
                errors.append(f"{{{n}:…}} has bad characters in variants")
                continue
            ru_forms = masked.ru_forms(n)
            if any(not f and r for f, r in zip(forms, ru_forms)):
                errors.append(f"{{{n}:…}} {EMPTY_FORM}")
                continue
            # forms are trimmed words (a few RU forms carry a trailing space: tolerated there)
            if any(f != f.strip() and r == r.strip() for f, r in zip(forms, ru_forms)):
                errors.append(f"{{{n}:…}} {SPACE_IN_FORM}")
                continue
            # the whole word goes inside {n:…}: a letter glued before it would double the stem
            if (m.start() and _is_letter(model_text[m.start() - 1])
                    and n not in ru_glued):
                errors.append(f"{{{n}:…}} {GLUED_BEFORE}")
                continue
            stem =masked.stems[n] if n < len(masked.stems) else ""
            prefix, variants = split_forms(forms, stem, d[1])
            t = masked.slots[n]
            try:
                out.append(prefix + str(encode_variants(t.group, t.type, d[0], variants)))
            except (struct.error, UnicodeEncodeError) as e:
                errors.append(f"{{{n}:…}} cannot be encoded: {e}")
    out.append(model_text[pos:])

    for n, c in enumerate(counts):
        if c != 1:
            token = f"{{{n}:…}}" if decoded[n] else f"[[{n}]]"
            errors.append(f"{token} x{c}")

    rest = _PH_RE.sub("", model_text)
    for junk in ("{", "}", "[[", "]]"):
        if junk in rest:
            errors.append(f"stray {junk!r} outside placeholders")

    if not errors:
        # tag order: a colour end / closing tag before its opener breaks the effect in game
        plain = [n for n in order if not decoded[n]]
        ru_plain = [n for n in range(len(masked.slots)) if not decoded[n]]
        uk_bad = _order_violations([masked.slots[n] for n in plain])
        if len(uk_bad) > len(_order_violations([masked.slots[n] for n in ru_plain])):
            errors.append(f"[[{plain[uk_bad[0]]}]] {TAG_ORDER_BROKEN} — keep the RU order of "
                          f"start/end markers")

    if errors:
        return None, errors
    markup = "".join(out)
    try:
        markup_to_raw(markup)
    except (ValueError, UnicodeEncodeError, struct.error) as e:
        return None, [f"result is not valid markup: {e}"]
    return markup, []
