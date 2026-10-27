"""Builds the (system, user) messages for the translation model."""
from .checks import visible_text
from .corpus import Entry
from .tags import VARIANT_LABELS, Masked, decode_variants

_WHO = {
    5: "стать: персонаж, підставлений у {115.0}",
    6: "стать: гравець (той, хто грає)",
    7: "стать: персонаж, підставлений у {115.1}",
    9: "форма множини числа: 1 | 2-4 | 5 і більше",
    17: "рід слова, на яке посилається тег (варіант може бути порожнім, якщо порожній у RU)",
    22: "відмінки назви предмета: називний | знахідний | давальний | родовий",
    23: "відмінки назви предмета: називний | знахідний | давальний | родовий",
    24: "рід/число слова, на яке посилається тег (варіант може бути порожнім, якщо порожній у RU)",
}

_BASE = """Ти — професійний локалізатор відеогри Animal Crossing: New Horizons. Перекладай репліку з англійської на українську.
Англійський текст — єдине джерело змісту й тону. Російський рядок наведено лише як контекст і шаблон розмітки: не копіюй його зміст і не калькуй.
Стиль: теплий, дружній, живий; зберігай характер персонажа й гру слів. До гравця звертайся на «ти». Пиши природною українською, без русизмів і росіянізмів. Апостроф — лише ASCII '.
Виведи ТІЛЬКИ переклад: без пояснень, приміток, лапок навколо всього тексту й префіксів на кшталт «Переклад:»."""

_MARKUP = """
Розмітка: у шаблоні є службові маркери [[0]], [[1]] тощо. Збережи кожен маркер рівно один раз, без змін, у доречному місці речення. Не вигадуй нових маркерів."""

_VARIANTS = """
Варіантні маркери мають вигляд {n:а|б|...}. Напиши українські варіанти в тій самій кількості, що в шаблоні, розділяючи їх «|», і зберігай номер n. Текст перед маркером + варіант = повне слово для кожного роду/відмінка. Ілюстрація механізму (вигадана): «придума{0:в|ла}» дає «придумав» для першого варіанта і «придумала» для другого. Підбирай закінчення слова, що стоїть перед маркером, а не окреме слово."""


def _variant_lines(masked: Masked) -> list:
    lines = []
    for n, tag in enumerate(masked.slots):
        if tag.group != 50:
            continue
        if decode_variants(tag) is None or tag.type not in VARIANT_LABELS:
            continue
        who = _WHO.get(tag.type, "")
        lines.append(f"- {{{n}:...}} (тип 50.{tag.type}): порядок варіантів {VARIANT_LABELS[tag.type]}"
                     + (f"; {who}" if who else ""))
    return lines


def build_messages(entry: Entry, masked: Masked, terms: dict, prev_error, plain: bool) -> tuple:
    en = visible_text(entry.en)
    if plain:
        system = _BASE
        ru = visible_text(entry.ru)
        parts = [f"EN:\n{en}", f"RU (контекст):\n{ru}"]
    else:
        system = _BASE + _MARKUP
        vl = _variant_lines(masked)
        if vl:
            system += _VARIANTS + "\nВаріантні маркери в цьому рядку:\n" + "\n".join(vl)
        parts = [f"EN:\n{en}", f"RU (шаблон):\n{masked.text}"]
    if terms:
        parts.append("Глосарій:\n" + "\n".join(f"{k} = {v}" for k, v in terms.items()))
    if prev_error:
        parts.append(f"Попередня спроба мала помилку: {prev_error}")
    return system, "\n\n".join(parts)
