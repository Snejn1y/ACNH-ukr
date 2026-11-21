"""Names of things (items, clothes, house parts, species...) whose RU string carries case tables.

Such a name is not rewritten from the RU template (that path copied Russian words and Russian
case forms into the tables). Instead the model translates the English name as plain text, then
gives the Ukrainian name's four case forms; the script builds the case tables from
those forms (one table per word that changes) and sets the gender byte of the leading 50.0 tag
from the same forms (gender_of).
"""
import re

from .tags import Tag, common_prefix, decode_variants, encode_variants, split_markup

CASE_GROUP, CASE_TYPE, CASE_SLOTS = 50, 22, 4
GENDER_GROUP, GENDER_TYPE = 50, 0
# 50.0 head byte 0 (docs/tags.md): 01 m, 02 f, 03 n, 05 plural; 00 (brand names) is kept as is
_GENDER_BYTE = {"ч": "01", "ж": "02", "с": "03", "мн": "05"}

NAME_SYSTEM_TASK = """
Завдання: переклади англійську назву (EN) українською — це назва предмета, одягу, частини будинку, виду тварини тощо в грі. EN — єдине джерело змісту; російська назва (RU) — лише контекст: не копіюй російських слів і не скорочуй слова, як у RU.
Відповідай лише назвою в називному відмінку, без розмітки й пояснень. Однину чи множину бери з EN. Назву пиши з малої літери, як у RU; з великої — лише власні імена."""

FORMS_SYSTEM_TASK = """
Завдання: дай чотири відмінкові форми української назви.
Відповідай ОДНИМ рядком: називний|знахідний|давальний|родовий
- Кожна форма — уся назва повністю. Називний — точно подана назва.
- Змінюй лише слова, які відмінюються в цій назві; решту слів повторюй без змін. У кожній формі однакова кількість слів і ті самі слова, змінюються лише закінчення.
Приклад (вигадана назва):
Назва: зелена шафа для капелюхів
зелена шафа для капелюхів|зелену шафу для капелюхів|зеленій шафі для капелюхів|зеленої шафи для капелюхів"""

# all forms of a word share its stem; a longer tail means another word (or junk)
MAX_TAIL = 5
_INSTRUMENTAL = re.compile(r"(ою|ею|єю|ом|ем|єм)$")

_GENDER_RE = re.compile(r"^\s*(ч|ж|с|мн)\s*[:.-]\s*", re.I)


def is_phrase_row(ru_markup: str) -> bool:
    """RU holds 4-slot case tables and nothing else but an optional leading 50.0 gender tag."""
    tables = 0
    for i, p in enumerate(split_markup(ru_markup)):
        if not isinstance(p, Tag):
            continue
        if (p.group, p.type) == (GENDER_GROUP, GENDER_TYPE) and i == 0:
            continue
        d = decode_variants(p)
        if (p.group, p.type) != (CASE_GROUP, CASE_TYPE) or not d or len(d[1]) != CASE_SLOTS:
            return False
        tables += 1
    return tables > 0


def parse_forms(answer: str, name: str):
    """(gender | None, [nom, acc, dat, gen]) from the model's forms answer, or an error string."""
    line = next((ln.strip() for ln in (answer or "").splitlines() if ln.strip()), "")
    gender = None
    m = _GENDER_RE.match(line)
    if m:
        gender = m.group(1).lower()
        line = line[m.end():]
    forms = [f.strip() for f in line.split("|")]
    if len(forms) != CASE_SLOTS:
        return f"forms_count: expected {CASE_SLOTS} forms, got {len(forms)}"
    if any(not f for f in forms):
        return "forms_empty: every form must be the whole name"
    if forms[0] != name.strip():
        return "forms_nom: the first form must be the name itself"
    units = [_units(f) for f in forms]
    if len({tuple(u[1::2]) for u in units}) != 1:
        return "forms_words: every form must have the same words, spaces and hyphens"
    for ws in zip(*(u[::2] for u in units)):
        stem = common_prefix(list(ws))
        if any(len(w) - len(stem) > MAX_TAIL for w in ws):
            return f"forms_stem: the forms of «{ws[0]}» are different words"
        # -ею/-єю is also the accusative of -ея/-єя nouns (космея → космею, алея → алею)
        if any(w != ws[0] and _INSTRUMENTAL.search(w)
               and not (ws[0][-2:] in ("ея", "єя") and w == ws[0][:-1] + "ю") for w in ws[1:]):
            return f"forms_case: «{ws[0]}» has an instrumental form (-ою/-ом); need acc, dat, gen"
    return gender, forms


def gender_of(forms: list):
    """ч/ж/с/мн of the name from its last word that declines (None when nothing declines)."""
    head = [ws for ws in zip(*(_units(f)[::2] for f in forms)) if len(set(ws)) > 1]
    if not head:
        return None
    nom, _, dat, gen = (w.lower() for w in head[-1])
    if dat.endswith(("ам", "ям")):
        return "мн"
    if nom.endswith(("а", "я")):
        if gen == nom:
            return "с"
        return "ж" if gen.endswith(("и", "і", "ї")) else "мн"
    if nom.endswith(("о", "е", "є")):
        return "с"
    if nom.endswith(("и", "і", "ї")):
        return "мн"
    return "ч"


def build_phrase_markup(ru_markup: str, forms: list, gender) -> str:
    """Ukrainian markup: RU's leading 50.0 tag (gender byte from `gender` when RU's is a plain
    gender class) + the name, a case table after the common stem of every word that changes."""
    lead = ""
    first = split_markup(ru_markup)[0]
    if isinstance(first, Tag) and (first.group, first.type) == (GENDER_GROUP, GENDER_TYPE):
        params = first.params
        if gender in _GENDER_BYTE and params[:2] in _GENDER_BYTE.values():
            params = _GENDER_BYTE[gender] + params[2:]
        lead = str(Tag(first.group, first.type, params, False))
    out = []
    for ws in zip(*(_units(f) for f in forms)):
        if len(set(ws)) == 1:
            out.append(ws[0])
            continue
        stem = common_prefix(list(ws))
        out.append(stem + str(encode_variants(CASE_GROUP, CASE_TYPE, "",
                                              [w[len(stem):] for w in ws])))
    return lead + "".join(out)


def match_ru_case(forms: list, ru_visible: str, names: list) -> list:
    """Lower the first letter when RU starts in lower case (item names do) and the name does not
    start with a character's name (`names`: the Ukrainian names of the characters in EN)."""
    ru_first = next((c for c in ru_visible if c.isalpha()), "")
    first = _units(forms[0])[0]
    if not (ru_first.islower() and first[:1].isupper()) or not first[1:].islower():
        return forms                       # "DIY", "LEGO": an abbreviation keeps its capitals
    if any(n and first.startswith(n[:max(3, len(n) - 1)]) for n in names):
        return forms
    return [f[0].lower() + f[1:] for f in forms]


def _units(form: str) -> list:
    """[word, separator, word, ...]: words split at spaces and hyphens (each part declines)."""
    return re.split(r"([ -])", form)
