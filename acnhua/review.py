"""The reviewer: a second local model that sees only EN and the Ukrainian translation and says
whether the Ukrainian is right (no russisms, no calques from Russian, the EN meaning kept).

Which model reviews is decided by `exam`: the owner's own corrections in series.tsv and
critters.tsv are the answer key (a proposal the owner changed = bad, one kept = good). The
dictionary check (unknown words) is a free first layer and is scored alongside.
"""
import json
import re
from pathlib import Path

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
    """The verdict, or None when the model gave none (an answer that ran on, a timeout)."""
    from .llm import LlmBadResponse, LlmTimeout
    try:
        answer = llm(url, model, REVIEW_SYSTEM, review_user(en, uk), 0.0, timeout)
    except (LlmBadResponse, LlmTimeout):
        return None
    return parse_verdict(answer)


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


def run_exam(llm, url, models, timeout, items=None, progress=print, cache_path=None) -> dict:
    """{name: score}: the dictionary alone, each model alone, and each model plus dictionary.
    An answer that is neither ОК nor ПОМИЛКА counts as flagged (a reviewer that cannot answer
    sends the line to the owner). `cache_path`: verdicts already asked are kept there, so a
    stopped exam goes on where it stopped."""
    items = exam_items() if items is None else items
    cache = {}
    if cache_path and Path(cache_path).is_file():
        cache = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    dictionary = [bool(unknown_words(uk)) for _, uk, _ in items]
    out = {"dictionary": score([(b, d) for (_, _, b), d in zip(items, dictionary)])}
    for model in models:
        flagged, unparsed = [], 0
        for i, (en, uk, _) in enumerate(items, 1):
            key = f"{model}\t{en}\t{uk}"
            if key in cache:
                v = cache[key]
            else:
                v = review(llm, url, model, en, uk, timeout)
                if cache_path:
                    cache[key] = v
                    Path(cache_path).write_text(json.dumps(cache, ensure_ascii=False),
                                                encoding="utf-8")
            unparsed += v is None
            flagged.append(v is None or not v[0])
            if i % 50 == 0:
                progress(f"[exam] {model}: {i}/{len(items)}")
        out[model] = score([(b, f) for (_, _, b), f in zip(items, flagged)])
        out[model]["unparsed"] = unparsed
        out[model + " + dictionary"] = score(
            [(b, f or d) for (_, _, b), f, d in zip(items, flagged, dictionary)])
        progress(f"[exam] {model} done: caught {out[model]['caught']}/{out[model]['bad']}, "
                 f"false alarms {out[model]['false_alarms']}/{out[model]['good']}")
    return out


# ------------------------------------------------------------------ reviewing translated names

LAST_ROUND = 2               # after this round a rejected name goes to the owner, not the model
REVIEW_FLAG = "review"


def _name_groups(db):
    """{representative id: [ids]} of the done item names (case-table strings) not written from
    names.tsv; identical EN+RU rows form one group, reviewed once."""
    from .phrase import is_phrase_row
    groups = {}
    for id_, en, ru in db._con.execute(
            "SELECT id, en, ru FROM lines WHERE archive='String' AND status='done' "
            "AND model<>'glossary' ORDER BY id"):
        if is_phrase_row(ru):
            groups.setdefault((en, ru), []).append(id_)
    return {ids[0]: ids for ids in groups.values()}


def export_names(db_path, path, round_: int) -> int:
    """Write `id\tEN\tUK` (UK in the nominative) of the names due for review `round_`:
    round 1 = every name not reviewed yet; later rounds = names rejected in the round before
    and translated again since. Returns the number written."""
    from .checks import visible_text
    from .db import StateDB
    from .names_markup import ru_nominative
    db = StateDB(db_path)
    try:
        out = []
        for rep, ids in _name_groups(db).items():
            done = {r for (r,) in db._con.execute(
                f"SELECT round FROM reviews WHERE line IN ({','.join('?' * len(ids))})", ids)}
            if round_ in done:
                continue
            if round_ > 1:
                prev = db._con.execute(
                    "SELECT ok FROM reviews WHERE line=? AND round=?", (rep, round_ - 1)).fetchone()
                if prev is None or prev[0]:
                    continue
            en, uk = db._con.execute("SELECT en, uk FROM lines WHERE id=?", (rep,)).fetchone()
            clean = lambda s: " ".join(s.split())
            out.append(f"{rep}\t{clean(visible_text(en))}\t{clean(ru_nominative(uk))}")
    finally:
        db.close()
    Path(path).write_text("id\tEN\tUK\n" + "".join(l + "\n" for l in out), encoding="utf-8")
    return len(out)


def import_verdicts(db_path, export_path, verdicts_path, round_: int) -> dict:
    """Store the reviewer's verdicts on an export. A rejected name is translated again with the
    note in its prompt; in the last round it stays done and gets the `review` flag for the
    owner instead. Returns {"ok": n, "requeued": n, "to_owner": n, "missing": n}."""
    from .db import StateDB, _now
    shown = {}
    for line in Path(export_path).read_text(encoding="utf-8").splitlines()[1:]:
        id_, _, uk = line.split("\t")
        shown[int(id_)] = uk
    verdicts = {}
    for line in Path(verdicts_path).read_text(encoding="utf-8-sig").splitlines():
        id_, _, v = line.partition("\t")
        if id_.strip().isdigit() and int(id_) in shown:
            verdicts[int(id_)] = parse_verdict(v)
    out = {"ok": 0, "requeued": 0, "to_owner": 0, "missing": len(shown) - len(verdicts)}
    db = StateDB(db_path)
    try:
        groups = _name_groups(db)
        with db._con:
            for rep, v in verdicts.items():
                if v is None:
                    out["missing"] += 1
                    continue
                ok, note = v
                db._con.execute(
                    "INSERT OR REPLACE INTO reviews(line, round, uk, ok, note, updated) "
                    "VALUES(?,?,?,?,?,?)", (rep, round_, shown[rep], int(ok), note or None, _now()))
                ids = groups.get(rep, [rep])
                marks = ",".join("?" * len(ids))
                if ok:
                    out["ok"] += 1
                elif round_ < LAST_ROUND:
                    db._con.execute(
                        f"UPDATE lines SET status='pending', uk=NULL, attempts=0, model=NULL, "
                        f"flags=NULL, terms=NULL, updated=? WHERE id IN ({marks})", [_now(), *ids])
                    out["requeued"] += 1
                else:
                    for id_, flags in db._con.execute(
                            f"SELECT id, flags FROM lines WHERE id IN ({marks})", ids).fetchall():
                        f = [x for x in json.loads(flags or "[]")
                             if not x.startswith(REVIEW_FLAG + ":")]
                        f.append(f"{REVIEW_FLAG}:{note}")
                        db._con.execute("UPDATE lines SET flags=? WHERE id=?",
                                        (json.dumps(f, ensure_ascii=False), id_))
                    out["to_owner"] += 1
    finally:
        db.close()
    return out
