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

LAST_ROUND = 3               # after this round a rejected name goes to the owner, not the model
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


def import_verdicts(db_path, export_path, verdicts_path, round_: int, groups=None,
                    last_round=None) -> dict:
    """Store the reviewer's verdicts on an export. A rejected name is translated again with the
    note in its prompt; in the last round it stays done and gets the `review` flag for the
    owner instead. Returns {"ok": n, "requeued": n, "to_owner": n, "missing": n}."""
    from .db import StateDB, _now
    shown = {}
    for line in Path(export_path).read_text(encoding="utf-8").splitlines()[1:]:
        cols = line.split("\t")     # names: id, EN, UK; text: id, EN, RU, UK, unknown words
        shown[int(cols[0])] = cols[3] if len(cols) >= 5 else cols[2]
    verdicts = {}
    for line in Path(verdicts_path).read_text(encoding="utf-8-sig").splitlines():
        id_, _, v = line.partition("\t")
        if id_.strip().isdigit() and int(id_) in shown:
            verdicts[int(id_)] = parse_verdict(v)
    out = {"ok": 0, "requeued": 0, "to_owner": 0, "missing": len(shown) - len(verdicts)}
    db = StateDB(db_path)
    try:
        groups = _name_groups(db) if groups is None else groups(db)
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
                elif round_ < (last_round or LAST_ROUND):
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


OWNER_FILE = "review_owner.tsv"     # the names only the owner can settle (series.tsv columns)


def _flagged(db) -> list:
    """(id, en, ru, uk, note) of one row per item name the review left to the owner, and of the
    names the model could not translate at all (identical EN+RU rows count once)."""
    from .phrase import is_phrase_row
    seen, out = set(), []
    for id_, en, ru, uk, flags, status in db._con.execute(
            "SELECT id, en, ru, uk, flags, status FROM lines WHERE archive='String' "
            "AND status IN ('done', 'failed') ORDER BY id"):
        notes = [f[len(REVIEW_FLAG) + 1:] for f in json.loads(flags or "[]")
                 if f.startswith(REVIEW_FLAG + ":")]
        if not is_phrase_row(ru) or (en, ru) in seen or not (notes or status == "failed"):
            continue
        seen.add((en, ru))
        out.append((id_, en, ru, uk, notes[0] if notes else "модель не змогла перекласти"))
    return out


def init_owner(db_path, path=OWNER_FILE) -> int:
    """Add the names waiting for the owner to `path`; the owner's entries stay as they are."""
    from .checks import visible_text
    from .db import StateDB
    from .names_markup import ru_nominative
    from .series import SeriesEntry, load_series, save_series
    entries = load_series(path)
    known = {e.term for e in entries}
    db = StateDB(db_path)
    try:
        rows = _flagged(db)
    finally:
        db.close()
    added = 0
    for id_, en, ru, uk, note in rows:
        term = f"{visible_text(en)} [{id_}]"
        if term not in known:
            name = ru_nominative(uk) if uk else ""
            entries.append(SeriesEntry(term, 0, note, ru_nominative(ru), name, name, True, False))
            added += 1
    save_series(path, entries)
    return added


def _owner_forms(name, cfg, llm):
    """[nom, acc, dat, gen] of the owner's name, or an error string. The owner may write the
    forms out ("червона космея|червону космею|червоній космеї|червоної космеї"): taken as is."""
    from .morph import dictionary_forms, fix_forms
    from .phrase import parse_forms
    from .prompt import forms_messages
    if "|" in name:
        parsed = parse_forms(name, name.split("|")[0])
        return parsed if isinstance(parsed, str) else parsed[1]
    forms = dictionary_forms(name)
    if isinstance(forms, list):
        return [name, *forms[1:]]
    system, user = forms_messages(name)
    o = cfg.ollama
    parsed = parse_forms(llm(o.url, o.primary, system, user, 0.2, o.timeout), name)
    return parsed if isinstance(parsed, str) else fix_forms(parsed[1])[0]


def apply_owner(cfg, path=OWNER_FILE, llm=None) -> dict:
    """Write the entries the owner marked as reviewed to the DB: an unchanged name only loses its
    review flag, a new one is declined and replaces the translation of all its rows."""
    from .checks import visible_text
    from .db import StateDB, _now
    from .llm import chat
    from .names_markup import ru_nominative
    from .phrase import build_phrase_markup, gender_of, match_ru_case
    from .series import load_series
    llm = llm or chat
    out = {"kept": 0, "written": 0, "failed": []}
    db = StateDB(cfg.paths.db)
    try:
        for e in load_series(path):
            if not e.reviewed or not e.chosen:
                continue
            rep = int(e.term.rsplit("[", 1)[1].rstrip("]"))
            en, ru = db._con.execute("SELECT en, ru FROM lines WHERE id=?", (rep,)).fetchone()
            rows = db._con.execute(
                "SELECT id, flags, status, model, uk FROM lines WHERE archive='String' AND en=? "
                "AND ru=? AND status IN ('done', 'failed')", (en, ru)).fetchall()
            name = e.chosen.split("|")[0]
            # written on an earlier run: the model is not asked for the forms again
            applied = rows and all(st == "done" and m == "owner" and u
                                   and ru_nominative(u) == name for _, _, st, m, u in rows)
            uk = None
            if e.chosen != e.proposal and not applied:
                forms = _owner_forms(e.chosen, cfg, llm)
                if isinstance(forms, str):
                    out["failed"].append(f"{e.term}: {forms}")
                    continue
                forms = match_ru_case(forms, visible_text(ru), [e.chosen.split("|")[0]])
                uk = build_phrase_markup(ru, forms, gender_of(forms))
            with db._con:
                for id_, flags, *_ in rows:
                    kept = [f for f in json.loads(flags or "[]")
                            if not f.startswith(REVIEW_FLAG + ":")]
                    db._con.execute("UPDATE lines SET flags=?, updated=? WHERE id=?",
                                    (json.dumps(kept, ensure_ascii=False), _now(), id_))
                    if uk is not None:
                        db._con.execute(
                            "UPDATE lines SET status='done', uk=?, model='owner' WHERE id=?",
                            (uk, id_))
            out["written" if uk is not None else "kept"] += 1
    finally:
        db.close()
    return out


TEXT_LAST_ROUND = 3   # round 2 kept the rejected wording (fixed): one more try


def text_groups(db):
    """{representative id: [ids]} of done non-name lines; identical EN+RU rows form one group."""
    groups = {}
    for id_, en, ru in db._con.execute(
            "SELECT id, en, ru FROM lines WHERE status='done' AND archive<>'String' "
            "AND model NOT IN ('glossary', 'owner') ORDER BY id"):
        groups.setdefault((en, ru), []).append(id_)
    return {ids[0]: ids for ids in groups.values()}


def import_text_verdicts(db_path, export_path, verdicts_path, round_: int) -> dict:
    """import_verdicts for dialogue and UI lines (see docs/review-text-prompt.md)."""
    return import_verdicts(db_path, export_path, verdicts_path, round_, text_groups,
                           TEXT_LAST_ROUND)


_FOLD = str.maketrans({"і": "и", "ї": "и", "є": "е", "ґ": "г", "ы": "и", "э": "е", "ё": "е",
                       "ъ": "", "'": "", "’": "", "ь": ""})
SIMILAR = 0.7   # UK~RU stem-sequence similarity from which a line may retell RU (round 1: 27%
                # of such lines were rejected, 80% with an unknown word too)


def _stems(text) -> list:
    from .checks import prompt_en
    return [w[:5] for w in re.findall(r"[а-яіїєґё]+", prompt_en(text).lower().translate(_FOLD))]


def suspicious(ru, uk, flags) -> list | None:
    """The unknown words of a line worth a review (a dictionary miss, or UK close to RU), or
    None when it looks fine."""
    from difflib import SequenceMatcher
    unknown = [f.split(":", 1)[1] for f in flags if f.startswith("unknown_word:")]
    r, u = _stems(ru), _stems(uk)
    similar = len(r) >= 5 and u and SequenceMatcher(None, r, u).ratio() >= SIMILAR
    return unknown if unknown or similar else None


def export_text(db_path, path, round_: int) -> int:
    """Write `id\tEN\tRU\tUK\tunknown_words` of the dialogue/UI lines due for review `round_`:
    round 1 = suspicious lines no reviewer has seen; later rounds = lines rejected in the round
    before and translated again since (identical EN+RU lines once)."""
    from .checks import prompt_en
    from .db import StateDB
    db = StateDB(db_path)
    try:
        out = []
        for rep, ids in text_groups(db).items():
            marks = ",".join("?" * len(ids))
            done = {r for (r,) in db._con.execute(
                f"SELECT round FROM reviews WHERE line IN ({marks}) AND round>0", ids)}
            if round_ in done:
                continue
            en, ru, uk, flags = db._con.execute(
                "SELECT en, ru, uk, flags FROM lines WHERE id=?", (rep,)).fetchone()
            if round_ == 1:
                if done:
                    continue
                unknown = suspicious(ru, uk, json.loads(flags or "[]"))
                if unknown is None:
                    continue
            else:
                prev = db._con.execute(
                    f"SELECT ok FROM reviews WHERE line IN ({marks}) AND round=?",
                    (*ids, round_ - 1)).fetchone()
                if prev is None or prev[0]:
                    continue
                unknown = [f.split(":", 1)[1] for f in json.loads(flags or "[]")
                           if f.startswith("unknown_word:")]
            one = lambda s: " ".join(prompt_en(s).split())
            out.append(f"{rep}\t{one(en)}\t{one(ru)}\t{one(uk)}\t{', '.join(unknown)}")
    finally:
        db.close()
    Path(path).write_text("id\tEN\tRU\tUK\tunknown_words\n" + "".join(l + "\n" for l in out),
                          encoding="utf-8")
    return len(out)
