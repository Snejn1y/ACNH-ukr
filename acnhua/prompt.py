"""Builds the (system, user) messages for the translation model.

Markup mode: the model rewrites the masked RU template into Ukrainian, keeping every
marker, while the meaning and tone come from EN. All illustrations are synthetic.
"""
from .checks import ELLIPSIS, prompt_en, stand_in, visible_text
from .corpus import Entry
from .tags import TAG_ORDER_BROKEN, VARIANT_LABELS, VARIANTS_COPIED, Masked, Tag, decode_variants

_WHO = {
    5: "стать персонажа, підставленого в текст",
    6: "стать гравця",
    7: "стать другого персонажа, підставленого в текст",
    9: "форма слова після числа: 1 | 2-4 | 5 і більше",
    17: "рід слова, до якого відноситься",
    22: "відмінок назви предмета: називний | знахідний | давальний | родовий",
    24: "рід/число слова, до якого відноситься",
}

_ROLE = """Ти — професійний локалізатор відеогри Animal Crossing: New Horizons українською мовою."""

_STYLE = """
Стиль: теплий, дружній, живий; зберігай характер персонажа й гру слів. До гравця звертайся на «ти».
Пиши природною українською: не калькуй російські слова, звороти й порядок слів, без русизмів. Літер ы, э, ъ, ё в українській немає. Апостроф — лише ASCII '.
Виведи ТІЛЬКИ результат: без пояснень, приміток, лапок навколо всього тексту й префіксів на кшталт «Переклад:»."""

_TASK_MARKUP = """
Завдання: перепиши російський шаблон (RU) українською мовою.
- Зміст і тон бери з англійського оригіналу (EN) — він головний. Якщо RU за змістом відрізняється від EN, слідуй EN.
- Російський текст шаблону повністю заміни українським: не лишай жодного російського слова й не перекладай RU дослівно — перекладай зміст EN.
- З RU бери розмітку: усі службові маркери [[0]], [[1]], … і {0:…}, {1:…}, …, а також переноси рядків.
- Результат — той самий шаблон, але українською: кожен маркер із RU присутній рівно один раз, з тим самим номером, біля відповідного слова чи фрази. Маркери не перекладай і не змінюй, нових не вигадуй.
- Маркер [[n]] завжди лишається [[n]] (саме з подвійними квадратними дужками), а {n:…} — {n:…}; ці дві форми не взаємозамінні.
- Маркери на самому початку чи в кінці рядка теж зберігай. Маркери, що стоять у RU поруч, тримай разом у тому ж порядку. Пара «початок/кінець виділення» обгортає те саме слово чи фразу, що й у RU.
- У EN підставні значення показано як <число>, <ім'я>, <предмет> тощо: це лише підказка змісту. У результат їх НЕ пиши — замість них став відповідний маркер із RU (див. список маркерів нижче)."""

_TASK_VARIANTS = """
Варіантні маркери {n:а|б|…}: гра підставляє один із варіантів залежно від роду, числа чи відмінка.
- Напиши українські закінчення в тій самій кількості варіантів, що в RU, розділяючи їх «|». Порожній варіант дозволений: {n:|а} означає «нічого» для першого й «а» для другого.
- Усередині варіантів не можна писати { } [ ] | чи інші маркери.
- Текст перед маркером + варіант = повне слово. Перевір КОЖЕН варіант: основа перед маркером + цей варіант мусить дати правильне українське слово.
- Російські закінчення з RU майже ніколи не підходять українському слову. Не переписуй варіанти з RU без змін — це помилка. Зазвичай межа між основою й варіантами в українському слові інша: зміни основу перед маркером і перенеси в варіанти ту частину, що змінюється.
- Якщо українські закінчення збіглися б із RU, зсунь межу (включи у варіанти більше літер слова), щоб варіанти відрізнялися від RU.
- Не обирай одну форму сам і не пиши «/» між формами: кожен {n:…} із RU має бути у відповіді, гра сама підставить потрібну форму.
Вигадані ілюстрації механізму: «придума{0:в|ла}» дає «придумав» / «придумала»; «яблук{1:о|а|}» дає «яблуко» / «яблука» / «яблук».
Вигаданий приклад зсуву межі: RU «Я прочитал{0:|а}» → НЕ «Я прочитав{0:|а}» (дає неіснуюче «прочитава»), а «Я прочита{0:в|ла}» (дає «прочитав» / «прочитала»).
Вигаданий приклад для числа: RU «{0:гриб|гриба|грибов}» → «{0:гриб|гриби|грибів}».
Вигаданий приклад: RU «[[0]]Я видел{1:|а} синего кита[[2]]!» → «[[0]]Я бачи{1:в|ла} синього кита[[2]]!»"""

_TASK_PLAIN = """
Завдання: переклади англійську репліку (EN) українською. EN — єдине джерело змісту й тону; російський рядок (RU) — лише контекст, не копіюй його й не калькуй.
У EN підставні значення показано як <число>, <ім'я>, <предмет> тощо: у переклад їх не пиши, просто побудуй речення так, ніби значення там є."""

# readable retry hints for checks.hard_errors codes (unmask errors are already readable)
_ERROR_HINTS = {
    "ru_letters": "ru_letters (є російські літери ы/э/ъ/ё)",
    "ru_copy": "ru_copy (текст лишився російським — напиши українською)",
    "stand_in": "stand_in (у тексті лишились <…>-підказки з EN — заміни їх маркерами з RU)",
    "stray_bracket": "stray_bracket (зайві дужки чи «|» поза маркерами; маркер пишеться як [[n]])",
    "bad_char": "bad_char (недопустимі символи: емодзі, ієрогліфи тощо — пиши лише українські "
                "літери й звичайну пунктуацію)",
}
_VARIANTS_COPIED_HINT = ("варіанти скопійовано з RU без змін; напиши українські закінчення: "
                         "зміни основу перед маркером так, щоб основа + кожен варіант давали "
                         "правильне українське слово, і варіанти відрізнялися від RU")
_TAG_ORDER_HINT = "маркер кінця стоїть перед маркером початку; збережи порядок початок/кінець як у RU"


def _hint(error: str) -> str:
    """Readable retry hint for one error of checks.hard_errors / tags.unmask."""
    code, _, detail = error.partition(":")
    if code in _ERROR_HINTS:
        return _ERROR_HINTS[code] + (f" [{detail}]" if detail else "")
    if error.endswith(VARIANTS_COPIED):
        return f"{error} ({_VARIANTS_COPIED_HINT})"
    if TAG_ORDER_BROKEN in error:
        return f"{error} ({_TAG_ORDER_HINT})"
    return error

# description of non-variant tags in the marker legend
_GROUP_DESC = {
    10: "пауза в мовленні",
    20: "звуковий ефект",
    40: "анімація персонажа",
    60: "службовий маркер",
    100: "службовий маркер",
}


def _desc(tag: Tag) -> str:
    g, t = tag.group, tag.type
    if g == 0 and t == 3:
        return "кінець виділення кольором" if tag.params == "ffff" else "початок виділення кольором"
    if g == 0 and t == 2:
        return "зміна розміру шрифту"
    if g == 0 and t == 4:
        return "нова сторінка діалогу"
    if g == 110 and t == 0:
        return f"три крапки «{ELLIPSIS}» (не дублюй їх крапками)"
    si = stand_in(tag)
    if si:
        return f"підставляється значення (у EN показано як {si})"
    if g == 50:
        return "граматичний маркер для наступного підставного слова (лиши перед ним)"
    if tag.closing:
        return "кінець ефекту"
    return _GROUP_DESC.get(g, "службовий маркер")


def _n_variants(k: int) -> str:
    """Ukrainian plural: 1 варіант, 2-4 варіанти, 5+ (and 11-14) варіантів."""
    if k % 10 == 1 and k % 100 != 11:
        return f"{k} варіант"
    if 2 <= k % 10 <= 4 and not 12 <= k % 100 <= 14:
        return f"{k} варіанти"
    return f"{k} варіантів"


def _legend(masked: Masked) -> list:
    lines = []
    for n, tag in enumerate(masked.slots):
        d = decode_variants(tag)
        if d and tag.type in VARIANT_LABELS:
            who = _WHO.get(tag.type, "")
            lines.append(f"- {{{n}:…}} — {_n_variants(len(d[1]))}, порядок {VARIANT_LABELS[tag.type]}"
                         + (f" ({who})" if who else ""))
        elif d:
            lines.append(f"- {{{n}:…}} — {_n_variants(len(d[1]))}")
        else:
            lines.append(f"- [[{n}]] — {_desc(tag)}")
    return lines


def _marker_list(masked: Masked) -> str:
    return ", ".join(f"{{{n}:…}}" if decode_variants(t) else f"[[{n}]]"
                     for n, t in enumerate(masked.slots))


def build_messages(entry: Entry, masked: Masked, terms: dict, prev_error, plain: bool) -> tuple:
    en = prompt_en(entry.en)
    if plain or not masked.slots:
        # no markers to carry over: translate EN directly, RU is only context (less calque)
        system = _ROLE + _TASK_PLAIN + _STYLE
        parts = [f"EN:\n{en}", f"RU (контекст):\n{visible_text(entry.ru)}"]
    else:
        system = _ROLE + _TASK_MARKUP
        if any(decode_variants(t) for t in masked.slots):
            system += _TASK_VARIANTS
        system += _STYLE + "\nМаркери в цьому рядку:\n" + "\n".join(_legend(masked))
        # template first, EN after it: measured 26/40 (EN first) vs 32-33/40 (RU first)
        parts = [f"RU (шаблон розмітки):\n{masked.text}", f"EN (зміст):\n{en}",
                 "Перепиши шаблон українською. У відповіді мають бути всі маркери: "
                 + _marker_list(masked)]
    if terms:
        parts.append("Глосарій:\n" + "\n".join(f"{k} = {v}" for k, v in terms.items()))
    if prev_error:
        hint = "; ".join(_hint(e) for e in prev_error.split("; "))
        parts.append(f"Попередня спроба мала помилку: {hint}. Виправ її.")
    return system, "\n\n".join(parts)
