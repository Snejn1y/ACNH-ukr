"""Tag splitting, group-50 grammar variants, and placeholder masking for the LLM.

See docs/tags.md for the meaning of each group-50 tag type.
"""
import re
import struct
from collections import Counter
from dataclasses import dataclass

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

# unmask error suffix for a {n:…} slot whose variants are RU's unchanged (RU endings glued to a
# Ukrainian base give non-words like "зробива"); prompt.py maps it to a Ukrainian retry hint
VARIANTS_COPIED = "variants copied from RU — write Ukrainian endings"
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


def mask(ru_markup: str) -> Masked:
    text, slots = [], []
    for part in split_markup(ru_markup):
        if isinstance(part, str):
            text.append(part)
            continue
        n = len(slots)
        slots.append(part)
        d = decode_variants(part)
        text.append(f"{{{n}:{'|'.join(d[1])}}}" if d else f"[[{n}]]")
    return Masked("".join(text), slots)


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


def non_variant_tags(markup: str) -> list:
    return [p for p in split_markup(markup) if isinstance(p, Tag) and not decode_variants(p)]


def tags_reordered(ru_markup: str, uk_markup: str) -> bool:
    """Non-variant tags appear in a different order than in RU (soft: pauses, effects moved)."""
    return non_variant_tags(uk_markup) != non_variant_tags(ru_markup)


def unmask(model_text: str, masked: Masked, reject_ru_variants: bool = True):
    """(markup, []) on success, (None, hard_errors) otherwise. Never raises on bad model text.

    reject_ru_variants: a {n:…} slot whose variants equal RU's (and are not all empty) is an
    error — RU endings are almost never valid Ukrainian. Off only for the RU round-trip test.
    """
    errors = []
    decoded = [decode_variants(t) for t in masked.slots]
    counts = [0] * len(masked.slots)
    out, pos, order = [], 0, []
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
                errors.append(f"[[{n}]] must be written as {{{n}:{'|'.join(d[1])}}}")
                continue
            out.append(str(masked.slots[n]))
        else:
            if not d:
                errors.append(f"{{{n}:…}} must be written as [[{n}]]")
                continue
            variants = body.split("|")
            if len(variants) != len(d[1]):
                errors.append(f"{{{n}:…}} has {len(variants)} variants, expected {len(d[1])}")
                continue
            bad = [v for v in variants if not _ok_variant(v)]
            if bad:
                errors.append(f"{{{n}:…}} has bad characters in variants")
                continue
            if reject_ru_variants and variants == d[1] and any(variants):
                errors.append(f"{{{n}:…}} {VARIANTS_COPIED}")
                continue
            t = masked.slots[n]
            try:
                out.append(str(encode_variants(t.group, t.type, d[0], variants)))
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
