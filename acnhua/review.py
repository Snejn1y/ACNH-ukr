"""The reviewer: a second local model that sees only EN and the Ukrainian translation and says
whether the Ukrainian is right (no russisms, no calques from Russian, the EN meaning kept).

Which model reviews is decided by `exam`: the owner's own corrections in series.tsv and
critters.tsv are the answer key (a proposal the owner changed = bad, one kept = good). The
dictionary check (unknown words) is a free first layer and is scored alongside.
"""
import re

from .critters import CRITTERS_FILE
from .morph import unknown_words
from .series import SERIES_FILE, load_series

REVIEW_SYSTEM = """Ти — редактор української локалізації відеогри Animal Crossing: New Horizons.

Тобі дають англійський оригінал (EN) і український переклад (UK). Перевір переклад:
- чи це природна українська: без русизмів, без слів, яких в українській немає, без кальок із російської (дослівно перекладених російських слів і зворотів);
- чи переклад передає зміст EN.
Стиль і смак не оцінюй: якщо переклад правильний, хоч і не єдино можливий, це ОК.

Відповідь — один рядок:
ОК — якщо переклад правильний;
ПОМИЛКА: <що не так і як правильно> — якщо ні.

Приклади (вигадані, не з гри):
EN: a sparkly stone path | UK: блестяща кам'яна доріжка → ПОМИЛКА: «блестяща» — русизм, правильно «блискуча»
EN: The lantern glows softly. | UK: Ліхтар м'яко світиться. → ОК
EN: wobbly chair | UK: шатаючийся стілець → ПОМИЛКА: «шатаючийся» — калька з російської, правильно «хиткий»
EN: moss carpet | UK: моховий килим → ОК"""


def review_user(en: str, uk: str) -> str:
    return f"EN: {en} | UK: {uk} →"


def parse_verdict(answer: str):
    """(True, "") for ОК, (False, note) for ПОМИЛКА, None when the answer is neither."""
    line = (answer or "").strip().splitlines()[0].split("→")[-1].strip() if answer else ""
    if re.match(r"(ОК|OK|Ок|Ok)\b", line):
        return True, ""
    m = re.match(r"ПОМИЛКА\s*:?\s*(.*)", line, re.I)
    if m:
        return False, m.group(1).strip()
    return None


def review(llm, url, model, en: str, uk: str, timeout: float):
    return parse_verdict(llm(url, model, REVIEW_SYSTEM, review_user(en, uk), 0.0, timeout))


# ------------------------------------------------------------------ the exam

def exam_items(series_path=SERIES_FILE, critters_path=CRITTERS_FILE) -> list:
    """[(EN, UK proposal, bad)] from the owner's reviews: bad = the owner changed it."""
    out = []
    for path, what in ((series_path, "series"), (critters_path, "critters")):
        for e in load_series(path):
            if not (e.reviewed and e.use and e.proposal):
                continue
            en = e.term if what == "critters" else f"{e.term} (у назвах: {e.examples})"
            out.append((en, e.proposal, e.chosen != e.proposal))
    return out


def score(results) -> dict:
    """results: [(bad, flagged)]. Recall: share of bad ones flagged; false alarms: share of good
    ones flagged."""
    bad = [f for b, f in results if b]
    good = [f for b, f in results if not b]
    return {"bad": len(bad), "caught": sum(bad), "good": len(good), "false_alarms": sum(good),
            "recall": sum(bad) / len(bad) if bad else 0.0,
            "false_alarm_rate": sum(good) / len(good) if good else 0.0}


def run_exam(llm, url, models, timeout, items=None, progress=print) -> dict:
    """{name: score}: the dictionary alone, each model alone, and each model plus dictionary.
    An answer that is neither ОК nor ПОМИЛКА counts as flagged (a reviewer that cannot answer
    sends the line to the owner)."""
    items = exam_items() if items is None else items
    dictionary = [bool(unknown_words(uk)) for _, uk, _ in items]
    out = {"dictionary": score([(b, d) for (_, _, b), d in zip(items, dictionary)])}
    for model in models:
        flagged, unparsed = [], 0
        for i, (en, uk, _) in enumerate(items, 1):
            v = review(llm, url, model, en, uk, timeout)
            unparsed += v is None
            flagged.append(v is None or not v[0])
            if i % 50 == 0:
                progress(f"[exam] {model}: {i}/{len(items)}")
        out[model] = score([(b, f) for (_, _, b), f in zip(items, flagged)])
        out[model]["unparsed"] = unparsed
        out[model + " + dictionary"] = score(
            [(b, f or d) for (_, _, b), f, d in zip(items, flagged, dictionary)])
    return out
