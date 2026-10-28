"""Model proposals for the name glossary: transliteration of renamed characters, puns, case forms.

Ukrainian text comes only from the local model (through acnhua.llm.chat); every answer is checked
before it is stored. The prompt examples are synthetic: invented names, none from the game.
"""
import re
import time

from .llm import LlmBadResponse, LlmModelMissing, LlmTimeout, LlmUnavailable, chat
from .names import NameEntry, load_names, save_names
from .names_markup import (
    fallback_forms, forms_error, gender_from_ru, ru_case_forms, ru_to_uk, table_units, uk_name)
from .translate import with_retry

TEMPERATURE = 0.3
PROGRESS_ENTRIES = 20
NO_PUN = "НЕМАЄ"
MAX_WORDS = 3     # a proposed name longer than this is a sentence, not a name
MAX_CHARS = 40

_ROLE = "Ти — професійний локалізатор відеогри Animal Crossing: New Horizons українською мовою."

BASE_SYSTEM = _ROLE + """

Завдання: запиши англійське ім'я персонажа українськими літерами (транскрипція за звучанням).
Правила: правопис 2019 року, англійське H передавай як «Г», W — як «В». Не перекладай значення імені, лише передай звучання.
Відповідай ТІЛЬКИ ім'ям українськими літерами, без пояснень і лапок.

Приклади (вигадані імена):
Fluffington -> Флафінгтон
Wobblewick -> Воблвік"""

PUN_SYSTEM = _ROLE + """

Завдання: визнач, чи англійське ім'я персонажа є очевидною грою слів, і якщо так — запропонуй українську ігрову назву.
Правила:
- За замовчуванням лишається подана транслітерація. Придумуй українське ім'я лише тоді, коли англійське ім'я — явний каламбур.
- Українське ім'я має бути коротким і природним, без русизмів.
- Відповідай рівно в одному з двох форматів: слово НЕМАЄ, або «Ім'я — коротке пояснення».

Приклади (вигадані імена):
Англійське ім'я: Zorbel. Транслітерація: Зорбел.
НЕМАЄ
Англійське ім'я: Sir Snoozeby. Транслітерація: Сер Снузбі.
Сонько — від «сонько», як snooze"""

FORMS_SYSTEM = _ROLE + """

Завдання: провідміняй слово, яке є частиною імені персонажа. Дано слово в називному відмінку та рід імені.
Відповідай ОДНИМ рядком: називний|знахідний|давальний|родовий — чотири повні форми слова, розділені символом «|», без пробілів і пояснень. Перша форма має збігатися з поданим словом.

Приклад (вигадане слово):
Слово: Флафінгтон, рід: чоловічий
Флафінгтон|Флафінгтона|Флафінгтону|Флафінгтона"""

_DASH = re.compile(r"\s+[—–-]\s+|\s*—\s*")
_GENDER = {"m": "чоловічий", "f": "жіночий"}


def one_line_chat(url, model, system, user, temperature, timeout) -> str:
    """chat() that stops at the end of the first line: only that line is used, and a model
    that goes on with more lines would spend minutes per name."""
    return chat(url, model, system, user, temperature, timeout, stop=["\n"])


def _ask(llm, cfg, system, user) -> str:
    o = cfg.ollama
    return llm(o.url, o.primary, system, user, TEMPERATURE, o.timeout)


def _first_line(answer: str) -> str:
    lines = [ln.strip() for ln in (answer or "").strip().splitlines() if ln.strip()]
    return lines[0] if lines else ""


def _apos(text: str) -> str:
    return text.replace("ʼ", "'").replace("’", "'")


def _name_ok(name: str) -> bool:
    return uk_name(name) and len(name) <= MAX_CHARS and len(name.split()) <= MAX_WORDS


def _trim(name: str) -> str:
    """Quotes and trailing punctuation off; a final dot stays only after an initial ("К.")."""
    name = name.strip("«»\"' ").rstrip(",;:!")
    if name.endswith(".") and not re.search(r"(^|\s)\w\.$", name):
        name = name[:-1].rstrip()
    return name


def _no_pun(text: str) -> bool:
    """НЕМАЄ alone or as the first word of the answer ("Немає гри слів", "Немає. ...")."""
    words = text.split()
    return not words or words[0].strip(" .!,;:«»\"'").upper() == NO_PUN


def propose_base(en: str, cfg, llm=one_line_chat):
    """Ukrainian transliteration of an English name; None unless the answer is a short name in
    Ukrainian letters."""
    name = _trim(_apos(_first_line(_ask(llm, cfg, BASE_SYSTEM, f"Англійське ім'я: {en}"))))
    return name if _name_ok(name) else None


def propose_pun(entry, cfg, llm=one_line_chat) -> tuple:
    """("-", "") when the model finds no pun, else (name, reason)."""
    base = entry.base or entry.chosen
    answer = _apos(_first_line(_ask(llm, cfg, PUN_SYSTEM,
                                    f"Англійське ім'я: {entry.en}. Транслітерація: {base}.")))
    if _no_pun(answer):
        return "-", ""
    parts = _DASH.split(answer, maxsplit=1)
    name = _trim(parts[0])
    if _no_pun(name) or not _name_ok(name) or _echo(name, base):
        return "-", ""
    return name, parts[1].strip() if len(parts) > 1 else ""


def _echo(pun: str, base: str) -> bool:
    """The "pun" is just the transliteration again."""
    return pun.casefold() == base.casefold()


def drop_echo_puns(names_path) -> int:
    """Turn saved puns that only repeat the transliteration into "no pun"; returns how many."""
    entries = load_names(names_path)
    n = 0
    for e in entries:
        if e.pun not in ("", "-") and _echo(e.pun, e.base or e.chosen):
            e.pun, e.pun_reason = "-", ""
            n += 1
    if n:
        save_names(names_path, entries)
    return n


def propose_forms(word: str, gender: str, ru_forms: list, cfg, llm=one_line_chat) -> tuple:
    """(forms, attention): the model's forms when they pass forms_error, else the fallback."""
    answer = _first_line(_ask(llm, cfg, FORMS_SYSTEM,
                              f"Слово: {word}, рід: {_GENDER.get(gender, 'невідомий')}"))
    forms = [f.strip() for f in answer.split("|")]
    err = forms_error(word, forms)
    if err is None:
        return forms, ""
    return fallback_forms(word, gender, ru_forms), f"forms_fallback: {err}"


# --- the run ---

def _forms_pending(e: NameEntry) -> bool:
    return (bool(e.forms) and e.forms_by == "fallback"
            and "forms_fallback:" not in e.attention)


def _needs(e: NameEntry) -> bool:
    if e.reviewed or e.source == "owner":
        return False
    if not e.chosen.strip():
        return e.base == "" and e.attention.startswith("ru_renamed:")
    return e.pun == "" or _forms_pending(e)


def _table_words(e: NameEntry) -> list:
    """Per RU table: (word, ru forms in UK letters), None when the name has no such word."""
    out = []
    for span, ru_forms in zip(table_units(e.ru, e.chosen), ru_case_forms(e.ru)):
        out.append((e.chosen[span[0]:span[1]], [ru_to_uk(f) for f in ru_forms]) if span else None)
    return out


def _do_base(e: NameEntry, cfg, llm) -> None:
    name = propose_base(e.en, cfg, llm)
    if name is None:
        return
    e.base = e.chosen = name
    e.source = "base"
    e.gender = e.gender or gender_from_ru(e.ru)
    e.forms = [fallback_forms(w[0], e.gender, []) if w else [] for w in _table_words(e)]
    e.forms_by = "fallback"


def _do_forms(e: NameEntry, cfg, llm) -> None:
    groups, attention = [], ""
    for i, w in enumerate(_table_words(e)):
        old = e.forms[i] if i < len(e.forms) else []
        if w is None:
            groups.append(old)
            attention = attention or "forms_fallback: the name has no word for a case table"
            continue
        forms, att = propose_forms(w[0], e.gender, w[1], cfg, llm)
        groups.append(forms)
        attention = attention or att
    e.forms = groups
    e.forms_by = "fallback" if attention else "model"
    if attention:
        e.attention = f"{e.attention}; {attention}" if e.attention else attention


def _eta(started: float, done: int, total: int) -> str:
    if not done:
        return "?"
    left = (time.monotonic() - started) / done * (total - done)
    return f"{int(left // 3600)}h{int(left % 3600 // 60):02d}m"


class _ChangedMeanwhile(Exception):
    """The entry was changed in names.tsv (the review page) while the model worked on it."""


def _owner_view(e: NameEntry) -> tuple:
    return e.chosen, e.source, e.reviewed, [list(g) for g in e.forms]


def _merge_save(path, e: NameEntry, seen: tuple) -> tuple:
    """Write `e` into names.tsv as it is on disk now, touching no other entry.

    Raises _ChangedMeanwhile when the file's copy of the entry is no longer `seen`."""
    disk = load_names(path)
    i = next((i for i, d in enumerate(disk) if d.key == e.key), None)
    if i is None or _owner_view(disk[i]) != seen:
        raise _ChangedMeanwhile(e.key)
    disk[i] = e
    save_names(path, disk)
    return _owner_view(e)


def _current(path, key):
    return next((d for d in load_names(path) if d.key == key), None)


def propose_all(cfg, names_path, llm=one_line_chat, max_minutes=None, sleep=time.sleep) -> dict:
    """Ask the model for what each entry still lacks; saves after every answer.

    Every save re-reads names.tsv and writes back only the entry just processed, so a review
    page (or another run) changing the file meanwhile loses nothing; an answer for an entry that
    was changed meanwhile is dropped. Stops cleanly on Ctrl+C, an unreachable Ollama (after
    retries), a missing model and the time limit; a rerun continues with what is left."""
    call = with_retry(llm, sleep)
    drop_echo_puns(names_path)
    todo = [e.key for e in load_names(names_path) if _needs(e)]
    started = time.monotonic()
    deadline = None if max_minutes is None else started + max_minutes * 60
    puns = forms_n = processed = 0
    try:
        for key in todo:
            if deadline is not None and time.monotonic() >= deadline:
                print(f"[names] time limit of {max_minutes} min reached", flush=True)
                break
            e = _current(names_path, key)
            if e is None or not _needs(e):
                processed += 1
                continue
            seen = _owner_view(e)
            try:
                if not e.chosen.strip():
                    _do_base(e, cfg, call)
                    seen = _merge_save(names_path, e, seen)
                if e.chosen.strip() and e.pun == "":
                    e.pun, e.pun_reason = propose_pun(e, cfg, call)
                    seen = _merge_save(names_path, e, seen)
                    puns += e.pun != "-"
                if e.chosen.strip() and _forms_pending(e):
                    _do_forms(e, cfg, call)
                    seen = _merge_save(names_path, e, seen)
                    forms_n += 1
            except _ChangedMeanwhile:
                print(f"[names] {key}: changed in names.tsv meanwhile; answer dropped", flush=True)
            except (LlmTimeout, LlmBadResponse) as ex:
                print(f"[names] {e.key}: {ex}; left for the next run", flush=True)
            except LlmModelMissing as ex:
                print(f"[names] {ex}; stopping. Check `ollama list` / config.toml.", flush=True)
                break
            except LlmUnavailable as ex:
                print(f"[names] Ollama unavailable ({ex}); stopping, rerun to continue",
                      flush=True)
                break
            processed += 1
            if processed % PROGRESS_ENTRIES == 0:
                print(f"[names] {processed}/{len(todo)}, {puns} puns, "
                      f"ETA {_eta(started, processed, len(todo))}", flush=True)
    except KeyboardInterrupt:
        print("[names] interrupted; the entry in progress stays as it was", flush=True)
    return {"puns": puns, "forms": forms_n,
            "left": sum(1 for e in load_names(names_path) if _needs(e))}
