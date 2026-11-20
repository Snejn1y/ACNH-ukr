"""Builds the (system, user) messages for the translation model.

Markup mode: the model rewrites the masked RU template into Ukrainian, keeping every
marker, while the meaning and tone come from EN. All illustrations are synthetic.
"""
from .checks import ELLIPSIS, en_extras, prompt_en, stand_in, visible_text
from .corpus import Entry
from .phrase import FORMS_SYSTEM_TASK, NAME_SYSTEM_TASK
from .tags import EMPTY_FORM, GLUED_BEFORE, SPACE_IN_FORM, TAG_ORDER_BROKEN, VARIANT_LABELS, Masked, Tag, decode_variants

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
Назви, які і в EN, і в RU написані латиницею (бренди, колаборації: Nook Inc., LEGO), лишай латиницею як є.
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
Варіантні маркери {n:форма1|форма2|…}: гра підставляє одну з форм залежно від роду, числа чи відмінка.
- Кожна форма — це ціле слово (повна словоформа) для свого випадку; порядок форм указано в списку маркерів нижче.
- Напиши повне українське слово для КОЖНОЇ форми, у тій самій кількості й тому ж порядку, що в RU, розділяючи форми «|». Не пиши частину слова перед маркером — усе слово всередині {n:…}.
- Форми не лишай порожніми (порожньою може бути лише та форма, що порожня в RU). Усередині не можна писати { } [ ] | чи інші маркери.
- Не обирай одну форму сам і не пиши «/» між формами: кожен {n:…} із RU має бути у відповіді, гра сама підставить потрібну форму.
Вигадані приклади: RU «Я {0:сделал|сделала} это!» → «Я {0:зробив|зробила} це!»; RU «5 {1:гриб|гриба|грибов}» → «5 {1:гриб|гриби|грибів}»; RU «[[0]]Я {1:видел|видела} синего кита[[2]]!» → «[[0]]Я {1:бачив|бачила} синього кита[[2]]!»"""

_TASK_PLAIN = """
Завдання: переклади англійську репліку (EN) українською. EN — єдине джерело змісту й тону; російський рядок (RU) — лише контекст, не копіюй його й не калькуй.
У EN підставні значення показано як <число>, <ім'я>, <предмет> тощо: у переклад їх не пиши, просто побудуй речення так, ніби значення там є."""

# readable retry hints for checks.hard_errors codes (unmask errors are already readable)
_ERROR_HINTS = {
    "ru_letters": "ru_letters (є російські літери ы/э/ъ/ё)",
    "ru_copy": "ru_copy (текст лишився російським — напиши українською)",
    "latin_extra": "latin_extra (англійські слова лишились неперекладеними — перекладай їх українською)",
    "latin_missing": "latin_missing (ці назви мають лишитися латиницею як в оригіналі)",
    "prompt_echo": "prompt_echo (у відповідь потрапив текст завдання чи зауваження — дай лише "
                   "переклад рядка)",
    "review_word": "review_word (ці слова рецензент забракував — не вживай їх, добери українські)",
    "stand_in": "stand_in (у тексті лишились <…>-підказки з EN — заміни їх маркерами з RU)",
    "stray_bracket": "stray_bracket (зайві дужки чи «|» поза маркерами; маркер пишеться як [[n]])",
    "bad_char": "bad_char (недопустимі символи: емодзі, ієрогліфи тощо — пиши лише українські "
                "літери й звичайну пунктуацію)",
    "unknown_word": "unknown_word (цих слів немає в українській мові — схоже на русизми чи "
                    "помилки; напиши замість них справжні українські слова)",
    "forms_agree": "forms_agree (прикметник не узгоджено з іменником за родом чи числом — "
                   "узгодь їх у назві)",
}
_EMPTY_FORM_HINT = "порожня форма; у кожній формі {n:…} напиши повне українське слово"
_GLUED_HINT = ("перед {n:…} приліплено літери; пиши ціле слово всередині {n:…}, "
               "нічого не приліплюй перед маркером")
_SPACE_HINT = "пробіли на краях форми; кожна форма {n:…} — слово без пробілів на початку й у кінці"
_VARIANT_COUNT_HINT = "кількість форм у {n:…} має бути така сама, як у RU; кожна форма — повне слово"
_TAG_ORDER_HINT = "маркер кінця стоїть перед маркером початку; збережи порядок початок/кінець як у RU"


def _hint_text(error: str):
    if error.endswith(EMPTY_FORM):
        return _EMPTY_FORM_HINT
    if error.endswith(GLUED_BEFORE):
        return _GLUED_HINT
    if error.endswith(SPACE_IN_FORM):
        return _SPACE_HINT
    if TAG_ORDER_BROKEN in error:
        return _TAG_ORDER_HINT
    if "variants, expected" in error:
        return _VARIANT_COUNT_HINT
    return None


def has_hint(error: str) -> bool:
    """The error gets an explanation in the retry prompt (translate._summary keeps it first)."""
    return error.partition(":")[0] in _ERROR_HINTS or _hint_text(error) is not None


def _hint(error: str) -> str:
    """Readable retry hint for one error of checks.hard_errors / tags.unmask."""
    code, _, detail = error.partition(":")
    if code in _ERROR_HINTS:
        return _ERROR_HINTS[code] + (f" [{detail}]" if detail else "")
    h = _hint_text(error)
    return f"{error} ({h})" if h else error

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


def _n_forms(k: int) -> str:
    """Ukrainian plural: 1 форма, 2-4 форми, 5+ (and 11-14) форм."""
    if k % 10 == 1 and k % 100 != 11:
        return f"{k} форма"
    if 2 <= k % 10 <= 4 and not 12 <= k % 100 <= 14:
        return f"{k} форми"
    return f"{k} форм"


def _legend(masked: Masked) -> list:
    lines = []
    for n, tag in enumerate(masked.slots):
        d = decode_variants(tag)
        if d and tag.type in VARIANT_LABELS:
            who = _WHO.get(tag.type, "")
            lines.append(f"- {{{n}:…}} — {_n_forms(len(d[1]))}, порядок {VARIANT_LABELS[tag.type]}"
                         + (f" ({who})" if who else ""))
        elif d:
            lines.append(f"- {{{n}:…}} — {_n_forms(len(d[1]))}")
        else:
            lines.append(f"- [[{n}]] — {_desc(tag)}")
    return lines


def _marker_list(masked: Masked) -> str:
    return ", ".join(f"{{{n}:…}}" if decode_variants(t) else f"[[{n}]]"
                     for n, t in enumerate(masked.slots))


SERIES_HINT = ("Як ці слова зазвичай пишемо в назвах предметів і тварин. Це підказка, не правило: "
               "якщо тут слово означає щось інше (разом із сусідніми — інший предмет чи тварину; "
               "або це дієслово чи інше значення), перекладай за змістом англійського тексту:")


def build_messages(entry: Entry, masked: Masked, terms: dict, prev_error, plain: bool,
                   names: dict | None = None, hints: dict | None = None,
                   en_template=False) -> tuple:
    """`terms`: glossary.txt, binding; `hints`: series words (series.tsv), followed by sense.
    `en_template`: `masked` is EN's markup (a reviewed line): EN is template and meaning at once."""
    en = prompt_en(entry.en)
    if plain or not masked.slots:
        # no markers to carry over: translate EN directly, RU is only context (less calque)
        system = _ROLE + _TASK_PLAIN + _STYLE
        parts = [f"EN:\n{en}", f"RU (контекст):\n{visible_text(entry.ru)}"]
        if getattr(entry, "review", ""):
            parts = parts[:1]   # rejected: often for retelling the loose RU; EN alone this time
    else:
        system = _ROLE + _TASK_MARKUP
        if any(decode_variants(t) for t in masked.slots):
            system += _TASK_VARIANTS
        system += _STYLE + "\nМаркери в цьому рядку:\n" + "\n".join(_legend(masked))
        # template first, EN after it: measured 26/40 (EN first) vs 32-33/40 (RU first)
        parts = [f"RU (шаблон розмітки):\n{masked.text}", f"EN (зміст):\n{en}",
                 "Перепиши шаблон українською. У відповіді мають бути всі маркери: "
                 + _marker_list(masked)]
        if en_template:
            parts = [f"EN (шаблон розмітки і зміст):\n{masked.text}",
                     "Переклади шаблон українською. У відповіді мають бути всі маркери: "
                     + _marker_list(masked)]
    extras = list(dict.fromkeys(stand_in(t) for t in en_extras(entry.en, entry.ru)))
    if extras and not en_template:
        parts.append("Виняток: " + ", ".join(extras) + " є лише в EN (у RU цього значення "
                     "немає). Якщо воно потрібне в реченні, пиши його саме так, з кутовими "
                     "дужками: гра підставить значення.")
    context = getattr(entry, "context", "")
    if context:
        parts.insert(0, context + "\n\nПереклади лише цей рядок:")
    if terms:
        parts.append("Глосарій:\n" + "\n".join(f"{k} = {v}" for k, v in terms.items()))
    if hints:
        parts.append(SERIES_HINT + "\n" + "\n".join(f"{k} = {v}" for k, v in hints.items()))
    if names:
        parts.append("Імена персонажів (якщо слово — ім'я персонажа, пиши саме так):\n"
                     + "\n".join(f"{k} = {v}" for k, v in names.items()))
    review = getattr(entry, "review", "")
    if review:
        parts.append("Рецензент забракував попередній переклад цього рядка: " + review
                     + ". Переклади так, щоб цієї помилки не було.")
    if prev_error:
        hint = "; ".join(_hint(e) for e in prev_error.split("; "))
        parts.append(f"Попередня спроба мала помилку: {hint}. Виправ її.")
    return system, "\n\n".join(parts)


NAME_RETRY_TASK = """
Завдання: переклади англійську назву предмета з гри українською. Це ОДНА річ: головне слово — останній іменник в EN (poster, topiary, sunglasses, counter, flooring), а всі слова перед ним його описують.
Правила:
1. У назві обов'язково є переклад головного іменника.
2. Переклади кожне слово EN, нічого не пропускай і не додавай.
3. Власні імена й бренди лишай, але вони не замінюють головний іменник.
4. Узгодь рід і число прикметників з іменником.
Приклади (вигадані):
EN: Rosie's banner -> банер Розі
EN: Harvest Day bench -> лавка до Дня врожаю
EN: tall oak shelf -> висока дубова полиця
Відповідай лише назвою в називному відмінку, з малої літери (власні імена з великої). Літер ы, э, ъ, ё в українській немає."""


def name_messages(entry: Entry, terms: dict, prev_error, names: dict | None = None,
                  hints: dict | None = None) -> tuple:
    """Step 1 for a name with case tables: the plain EN-to-UK prompt, worded for a name.
    A name the reviewer rejected gets a stricter prompt: the model ignored the note in the plain
    one and kept losing the head noun, so no RU and no series hints (they gave it a part of the
    name to stop at)."""
    review = getattr(entry, "review", "")
    if review:
        return _ROLE + NAME_RETRY_TASK, _name_retry_user(entry, terms, names, review, prev_error)
    _, user = build_messages(entry, Masked("", []), terms, prev_error, True, names, hints)
    return _ROLE + NAME_SYSTEM_TASK + _STYLE, user


def _name_retry_user(entry, terms, names, review, prev_error) -> str:
    parts = [f"EN: {visible_text(entry.en)}"]
    if terms:
        parts.append("Глосарій:\n" + "\n".join(f"{k} = {v}" for k, v in terms.items()))
    if names:
        parts.append("Імена:\n" + "\n".join(f"{k} = {v}" for k, v in names.items()))
    parts.append("Зауваження рецензента (англійською поясняє, що означає EN): " + review)
    if prev_error:
        parts.append("Попередня спроба мала помилку: "
                     + "; ".join(_hint(e) for e in prev_error.split("; ")) + ". Виправ її.")
    return "\n\n".join(parts)


def forms_messages(name: str) -> tuple:
    """Step 2: gender and the four case forms of the Ukrainian name."""
    return _ROLE + FORMS_SYSTEM_TASK, f"Назва: {name}"
