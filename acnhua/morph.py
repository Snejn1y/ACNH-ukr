"""Dictionary check of the model's case forms for names of things (pymorphy3, Ukrainian).

A form that is not the right case of the same word is replaced by the dictionary's form. Words
the dictionary does not know (made-up names, rare adjectives) keep the model's forms.
"""
import re

CASES = ("nomn", "accs", "datv", "gent")
_SEP = re.compile(r"([ -])")
_SKIP = {"Surn", "Name", "Patr"}     # a word read as a surname/first name: prefer common words
_morph = None


def _analyzer():
    global _morph
    if _morph is None:
        try:
            import pymorphy3
        except ImportError:
            _morph = False
            print("[morph] pymorphy3 not installed: case forms are not checked "
                  "(pip install pymorphy3 pymorphy3-dicts-uk)", flush=True)
        else:
            _morph = pymorphy3.MorphAnalyzer(lang="uk")
    return _morph or None


def _same_kind(f, p) -> bool:
    if f.tag.number != p.tag.number:
        return False
    return p.tag.number == "plur" or p.tag.gender is None or f.tag.gender == p.tag.gender


def _valid(p, case: str) -> set:
    return {f.word for f in p.lexeme if case in f.tag and _same_kind(f, p)}


def _best_parse(m, ws: tuple):
    """The nominative reading of ws[0] under which most of the model's forms are right."""
    cands = [p for p in m.parse(ws[0].lower()) if "nomn" in p.tag]
    if not cands:
        return None
    def score(p):
        right = sum(w.lower() in _valid(p, c) for w, c in zip(ws, CASES))
        return right, not (_SKIP & p.tag.grammemes)
    return max(cands, key=score)


def _fix_unit(m, ws: tuple, inanimate_head: bool) -> tuple:
    if len(set(ws)) == 1 or not m.word_is_known(ws[0].lower()):
        return ws, 0
    p = _best_parse(m, ws)
    if p is None:
        return ws, 0
    out, fixed = [ws[0]], 0
    nom = ws[0].lower()
    for w, case in zip(ws[1:], CASES[1:]):
        ok = _valid(p, case)
        if case == "accs" and inanimate_head and nom in ok:
            ok = {nom}           # an inanimate thing: accusative = nominative (not the "-ого" one)
        if w.lower() in ok or not ok:
            out.append(w)
            continue
        if ok == {nom}:
            new = nom
        else:
            inf = p.inflect({case})
            new = inf.word if inf and inf.word in ok else sorted(ok)[0]
        out.append(new[0].upper() + new[1:] if ws[0][:1].isupper() else new)
        fixed += 1
    return tuple(out), fixed


def _inanimate(m, columns: list) -> bool:
    """The last noun that declines is inanimate (adjectives then take acc = nom)."""
    for ws in reversed(columns):
        if len(set(ws)) == 1:
            continue
        for p in m.parse(ws[0].lower()):
            if "nomn" in p.tag and p.tag.POS == "NOUN" and not (_SKIP & p.tag.grammemes):
                return "anim" not in p.tag
    return True


def fix_forms(forms: list) -> tuple:
    """(forms, number of word forms replaced) for [nom, acc, dat, gen] of one name."""
    m = _analyzer()
    if m is None:
        return forms, 0
    units = [_SEP.split(f) for f in forms]
    columns = list(zip(*units))
    inanimate = _inanimate(m, columns[::2])
    fixed = 0
    for i in range(0, len(columns), 2):
        columns[i], n = _fix_unit(m, columns[i], inanimate)
        fixed += n
    return ["".join(col[k] for col in columns) for k in range(len(forms))], fixed


def _noun(m, w: str):
    ps = [p for p in m.parse(w.lower()) if p.tag.POS == "NOUN" and "nomn" in p.tag
          and not (_SKIP & p.tag.grammemes)]
    return ps[0] if ps and m.word_is_known(w.lower()) else None


def _adjectives(m, w: str) -> list:
    return [p for p in m.parse(w.lower()) if p.tag.POS == "ADJF" and "nomn" in p.tag]


def _agrees(a, head) -> bool:
    # the Ukrainian dictionary marks only plural ("plur"); singular has no number grammeme
    if head.tag.number == "plur":
        return a.tag.number == "plur"
    return a.tag.number != "plur" and a.tag.gender == head.tag.gender


def _adj_form(a, case: str, head) -> str:
    """Adjective `a` (nominative, agreeing with `head`) in `case`."""
    if case == "accs":
        plain = head.tag.number == "plur" or head.tag.gender in ("masc", "neut")
        if not plain:     # feminine: the short -у form, not the old -ую
            return min((f.word for f in a.lexeme if "accs" in f.tag and _same_kind(f, a)), key=len)
        if "anim" in head.tag and head.tag.gender != "neut":
            case = "gent"
        else:
            return a.word
    return a.inflect({case}).word


def _cap(word: str, like: str) -> str:
    return word[0].upper() + word[1:] if like[:1].isupper() else word


def dictionary_forms(name: str):
    """[nom, acc, dat, gen] of a name declined by the dictionary; "forms_agree: ..." when an
    adjective does not agree with its noun; None when a word that declines is unknown.

    The first noun is the head: it and the adjectives before it decline; words after it
    ("для йоги", "медсестри") and compound prefixes before a hyphen ("темно-") stay."""
    m = _analyzer()
    if m is None:
        return None
    units = _SEP.split(name)
    words = units[::2]
    # the head: the first word that can only be a noun ("сіра", "золота" are nouns too), else
    # the first that can be a noun
    nouns = [i for i, w in enumerate(words) if _noun(m, w)]
    head_i = next((i for i in nouns if not _adjectives(m, words[i])), nouns[0] if nouns else None)
    if head_i is None:
        if all(not _adjectives(m, w) and not m.parse(w.lower())[0].tag.POS == "NOUN"
               for w in words if m.word_is_known(w.lower())) and all(
                   m.word_is_known(w.lower()) for w in words):
            return [name] * 4        # nothing declines (кімоно-like words parse as Fixd nouns)
        return None
    head = _noun(m, words[head_i])
    if "Fixd" in head.tag:
        return [name] * 4
    plan = {}                      # unit index -> callable(case) -> word
    for i in range(head_i):
        w = words[i]
        if units[2 * i + 1:2 * i + 2] == ["-"]:
            continue               # "темно-" in "темно-коричневі"
        if not m.word_is_known(w.lower()):
            return None
        adjs = [a for a in _adjectives(m, w) if _agrees(a, head)]
        if not adjs and _adjectives(m, w):
            # does not agree with its noun ("коричнева двері"): put it in the noun's gender/number
            want = {"nomn", "plur"} if head.tag.number == "plur" else {"nomn", head.tag.gender}
            fixed = _adjectives(m, w)[0].inflect(want)
            if fixed is None:
                return f"forms_agree:«{w}» / «{words[head_i]}»"
            adjs = [fixed]
            units[2 * i] = _cap(fixed.word, w)
        if not adjs:
            continue               # an invariable word (numeral, adverb...)
        plan[i] = lambda case, a=adjs[0], w=w: _cap(_adj_form(a, case, head), w)
    plan[head_i] = lambda case, w=words[head_i]: _cap(head.inflect({case}).word, w)
    out = []
    for case in CASES:
        us = list(units)
        if case != "nomn":
            for i, f in plan.items():
                try:
                    us[2 * i] = f(case)
                except AttributeError:   # the dictionary has no such form: the model declines it
                    return None
        out.append("".join(us))
    return out


def unknown_words(name: str) -> list:
    """Lower-case Cyrillic words the dictionary does not know (likely russisms or calques)."""
    m = _analyzer()
    if m is None:
        return []
    return [w for w in _SEP.split(name)[::2]
            if w[:1].islower() and re.fullmatch(r"[а-яіїєґ']{3,}", w) and not m.word_is_known(w)]


_TEXT_WORD = re.compile(r"(?<![\w'’])[А-ЯІЇЄҐа-яіїєґ][а-яіїєґ'’]{2,}(?![\w'’])")
# common words the dictionary lacks, and interjections
_KNOWN = set("""вже немає нема теж ого вау ура небудь ага угу ой ох ах хм ну йой оу ех тсс""".split())


def unknown_text_words(text: str, names=()) -> list:
    """Words of a visible text the dictionary does not know: most are Russian words in Ukrainian
    letters ("значит", "теперь"). Capitalized words count too (sentence starts), but words that
    begin like a name in `names` (lower case; declined forms: "блезерсом") are skipped."""
    m = _analyzer()
    if m is None:
        return []
    out = []
    for w in _TEXT_WORD.findall(text):
        low = w.lower().replace("’", "'")
        if low in _KNOWN or m.word_is_known(low) or re.search(r"(.)\1\1", low):
            continue                                   # "брррр", "суууупер": sounds, not words
        if any(len(n) >= 3 and low.startswith(n[:max(3, len(n) - 2)]) for n in names):
            continue
        out.append(low)
    return list(dict.fromkeys(out))
