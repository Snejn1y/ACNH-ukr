"""Per-line translation with model escalation, plain-mode fallback, and the resumable run loop."""
import re
import struct
import time
from .fit import is_phrase_list
from dataclasses import dataclass, field, replace
from pathlib import Path

from .checks import (ELLIPSIS, LATIN_MISSING, en_extras, hard_errors, latin_missing,
                     line_limits, load_charset, load_rusisms, normalize_quotes, soft_flags,
                     stand_in, take_stand_ins, visible_text)
from .dashboard import write_dashboard
from .db import StateDB
from .formats.msbt import markup_to_raw
from .fit import FIT_FILE, load_fit
from .glossary import load_glossary, terms_in
from .llm import LlmBadResponse, LlmModelMissing, LlmTimeout, LlmUnavailable, chat
from .morph import dictionary_forms, fix_forms, unknown_text_words, unknown_words
from .names import NAMES_FILE, apply_names, load_names, missing_special_names, prompt_names
from .phrase import (build_phrase_markup, gender_of, is_phrase_row, match_ru_case,
                     parse_forms)
from .prompt import build_messages, forms_messages, has_hint, name_messages
from .critters import CRITTERS_FILE, critters_glossary
from .scene import scene_context
from .song import add_syllable_tags, is_song, strip_song
from .series import SERIES_ARCHIVE, SERIES_FILE, series_glossary
from .tags import Masked, Tag, decode_variants, mask, split_markup, unmask
from .wrap import is_multiline, rewrap

BATCH = 20
PLAIN_TEMPERATURE = 0.2
SECONDARY_TEMPERATURE = 0.2
PROGRESS_ROWS = 20
PROGRESS_SECONDS = 60
AUTO_PLACED = "tags_auto_placed"
FORMS_FIXED = "forms_fixed"   # case forms of a name corrected by the dictionary (acnhua.morph)
LATIN_EXTRA = "latin_extra"    # English words left in a name the Russian translated
UNKNOWN_WORD = "unknown_word"  # a word the dictionary does not know (russism? calque?)
REVIEW_WORD = "review_word"    # a word the reviewer named as wrong is back in the new translation
# waits (s) before re-trying an unreachable Ollama; ~10 min in all, then the run stops
RETRY_DELAYS = (10, 20, 40, 80, 160, 290)
LAST_ERROR_MAX = 300


@dataclass
class Result:
    status: str              # "done" | "failed" | "skipped"
    uk: str | None
    attempts: int
    model: str | None
    flags: list = field(default_factory=list)
    terms: list = field(default_factory=list)


# ---------------------------------------------------------------- plain-mode tag placement

def _word_boundaries(text: str) -> list:
    """Indices where a word starts or ends (plus 0 and len)."""
    out = {0, len(text)}
    for i in range(1, len(text)):
        if text[i - 1].isspace() != text[i].isspace():
            out.add(i)
    return sorted(out)


def place_tags_plain(ru_markup: str, uk_plain: str) -> str | None:
    """Insert RU tags into tagless UA text at proportional word boundaries.

    None if RU has variant (grammar) tags: their content cannot be guessed.
    """
    parts = split_markup(ru_markup)
    groups, pos, cur = [], 0, None   # groups: [(chars_before, chars_after_placeholder, [tags])]
    for p in parts:
        if isinstance(p, Tag):
            if decode_variants(p):
                return None
            if cur is None:
                cur = [pos, []]
                groups.append(cur)
            cur[1].append(str(p))
        else:
            pos += len(p)
            cur = None
    total = pos
    if not groups:
        return uk_plain
    bounds = _word_boundaries(uk_plain)
    n = len(uk_plain)
    placed, last = [], 0
    for before, tags in groups:
        if before == 0:
            at = 0
        elif before == total:
            at = n
        else:
            target = before / total * n
            at = min(bounds, key=lambda b: (abs(b - target), b))
        at = max(at, last)   # keep group order
        last = at
        placed.append((at, "".join(tags)))
    out, prev = [], 0
    for at, tags in placed:
        out.append(uk_plain[prev:at])
        out.append(tags)
        prev = at
    out.append(uk_plain[prev:])
    return "".join(out)


# ---------------------------------------------------------------- one line

def _is_empty(markup: str) -> bool:
    return not visible_text(markup).strip()


# not text but word lists the game checks the player's letters against (three-letter starts of
# Russian words, one row per letter); a model only makes nonsense of them, the RU list stays
DATA_FILES = ("MailCheck/",)


def _same_tags(a: str, b: str) -> bool:
    tags = lambda m: sorted(str(p) for p in split_markup(m) if isinstance(p, Tag))
    return bool(tags(a)) and tags(a) == tags(b)


def _is_data(entry) -> bool:
    return entry.file.startswith(DATA_FILES)


_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def _kept_english(entry) -> bool:
    """The Russian version left the line in English (credits: staff names, job titles)."""
    return entry.ru == entry.en and not _CYRILLIC.search(entry.ru)


def _no_letters(markup: str) -> bool:
    """Visible text without any letter (e.g. ': ', ' = '): nothing to translate."""
    return not any(c.isalpha() for c in visible_text(markup))


def _edges(text: str) -> tuple:
    """(leading, trailing) whitespace of `text` (spaces, NBSP, newlines...)."""
    if not text.strip():
        return "", ""
    lead = text[:len(text) - len(text.lstrip())]
    return lead, text[len(text.rstrip()):]


def restore_edges(uk_markup: str, ref: str) -> str:
    """Put the edge whitespace of the RU reference text back (the model answer is stripped)."""
    lead, trail = _edges(ref)
    return lead + uk_markup.strip() + trail


def _has_variant_tags(markup: str) -> bool:
    return any(isinstance(p, Tag) and decode_variants(p) for p in split_markup(markup))


def _plan(cfg, ru: str, plain_only=False) -> list:
    """[(model, temperature, plain)] in escalation order."""
    o = cfg.ollama
    # no secondary: Ollama would swap models on every hard line (20+ s), for under 3% of the lines
    second = [(o.secondary, SECONDARY_TEMPERATURE)] if o.secondary else []
    if plain_only:
        return [(m, t, True) for m, t in [(o.primary, t) for t in o.temperatures] + second]
    plan = [(m, t, False) for m, t in [(o.primary, t) for t in o.temperatures] + second]
    has_tags = any(isinstance(p, Tag) for p in split_markup(ru))
    if has_tags and not _has_variant_tags(ru):
        plan.append((o.primary, PLAIN_TEMPERATURE, True))
    return plan


def _summary(errors: list, limit: int = 300) -> str:
    """Errors joined by "; " within `limit` chars. Errors with a retry hint come first and whole
    errors are dropped from the end (never cut mid-way), so truncation never loses a hint."""
    ordered = sorted(errors, key=lambda e: not has_hint(e))   # stable: hinted first
    out, size = [], 0
    for e in ordered:
        add = len(e) + (2 if out else 0)
        if size + add > limit - 5 and out:
            out.append("...")
            break
        out.append(e if len(e) <= limit else e[:limit - 3] + "...")
        size += add
    return "; ".join(out)


def _valid_markup(markup: str) -> bool:
    try:
        markup_to_raw(markup)
    except (ValueError, UnicodeEncodeError, struct.error):
        return False
    return True


_SENTINEL = 0xE000   # private-use characters marking insertions in a plain answer


def _insert_stand_in(part):
    """The stand-in of an insertion tag (name, number, item), else None."""
    if not isinstance(part, Tag) or decode_variants(part):
        return None
    s = stand_in(part)
    return None if s == ELLIPSIS else s


def _attempt(entry, masked, text: str, plain: bool, charset=None):
    """(uk_markup | None, errors) for one raw model answer."""
    text = normalize_quotes(text)
    extras = en_extras(entry.en, entry.ru)
    if plain:
        ru_vis = visible_text(entry.ru)
        # an insertion written as its stand-in (<прізвисько>) marks where the tag goes: a
        # private-use sentinel there, RU's own tag first, else an EN-only one; RU's other tags
        # are placed by position as before
        ru_parts, used = split_markup(entry.ru), []
        for k, p in enumerate(ru_parts):
            s = _insert_stand_in(p)
            if s and s in text:
                text = text.replace(s, chr(_SENTINEL + len(used)), 1)
                used.append(p)
                ru_parts[k] = ""
        text, more = take_stand_ins(text, extras, lambda j: chr(_SENTINEL + len(used) + j))
        used += more
        if used and charset is not None:
            charset = charset | {chr(_SENTINEL + j) for j in range(len(used))}
        errs = hard_errors(text, ru_vis, charset)
        # the tagless prompt has no markers: any marker syntax in the answer is junk
        # (hard_errors ignores well-formed [[n]] / {n:…}, which only make sense in markup mode)
        if any(c in text and c not in ru_vis for c in "[]{}|") and "stray_bracket" not in errs:
            errs.append("stray_bracket")
        if errs:
            return None, errs
        rest = "".join(str(p) for p in ru_parts)
        uk = place_tags_plain(rest, text)
        if uk is None:
            return None, ["tags_not_placeable"]
        ru_tags = [p for p in split_markup(rest) if isinstance(p, Tag)]
        uk_tags = [p for p in split_markup(uk) if isinstance(p, Tag)]
        for j, t in enumerate(used):
            uk = uk.replace(chr(_SENTINEL + j), str(t))
        if uk_tags != ru_tags or not _valid_markup(uk):
            return None, ["stray_markup"]
        return uk, []
    for n, t in enumerate(masked.slots):
        # RU's insertion written as its stand-in instead of its marker: the marker it stands for
        s = _insert_stand_in(t)
        if s and f"[[{n}]]" not in text and s in text:
            text = text.replace(s, f"[[{n}]]", 1)
    base = len(masked.slots)
    text, used = take_stand_ins(text, extras, lambda j: f"[[{base + j}]]")
    if used:   # extra slots, each written once: unmask turns them into the EN tags
        stems = list(masked.stems) + [""] * (base - len(masked.stems))
        masked = Masked(masked.text, masked.slots + used, stems + [""] * len(used))
    errs = hard_errors(text, masked.text, charset)
    if errs:
        return None, errs
    return unmask(text, masked)


def _name_attempt(entry, cfg, terms, name_lines, prev_error, model, temperature, llm, charset,
                  hints=None):
    """(uk_markup | None, errors, name_step_failed, flags) for one two-step attempt on a name."""
    o = cfg.ollama
    system, user = name_messages(entry, terms, prev_error, name_lines, hints)
    name = normalize_quotes(llm(o.url, model, system, user, temperature, o.timeout)).strip()
    errs = hard_errors(name, visible_text(entry.ru), charset)
    if "\n" in name:
        errs.append("multiline_name")
    lost = latin_missing(visible_text(entry.en), visible_text(entry.ru), name)
    if lost:
        errs.append(f"{LATIN_MISSING}:{', '.join(lost)}")
    # English left in a name the Russian translated ("DIY workbench" for "верстак для поделок")
    ru_latin = set(re.findall(r"[A-Za-z]+", visible_text(entry.ru)))
    extra = [w for w in re.findall(r"[A-Za-z]+", name) if w not in ru_latin]
    if extra:
        errs.append(f"{LATIN_EXTRA}:{', '.join(dict.fromkeys(extra))}")
    if errs:
        return None, errs, True, []
    # the dictionary declines the name when it knows the words; else the model, then checked
    forms, fixed = dictionary_forms(name), 0
    if isinstance(forms, str):
        return None, [forms], True, []    # an adjective that does not agree: fix the name
    if forms is None:
        system, user = forms_messages(name)
        answer = normalize_quotes(llm(o.url, model, system, user, temperature, o.timeout))
        parsed = parse_forms(answer, name)
        if isinstance(parsed, str):
            return None, [parsed], False, []
        forms, fixed = fix_forms(parsed[1])   # the model's gender is unreliable: not used
    elif forms[0] != name:
        fixed = "agree"                       # an adjective put in its noun's gender/number
    forms = match_ru_case(forms, visible_text(entry.ru), list(name_lines.values()))
    gender = gender_of(forms)
    errs = hard_errors(" ".join(forms), visible_text(entry.ru), charset)
    if errs:
        return None, errs, False, []
    uk = build_phrase_markup(entry.ru, forms, gender)
    if not _valid_markup(uk) or not all(decode_variants(p) for p in split_markup(uk)
                                        if isinstance(p, Tag) and p.type == 22):
        return (None, ["forms_chars: a case form has characters a case table cannot hold"],
                False, [])
    flags = [f"{FORMS_FIXED}:{fixed}"] if fixed else []
    return uk, [], False, flags + [f"{UNKNOWN_WORD}:{w}" for w in unknown_words(forms[0])]


def _translate_name(entry, cfg, terms, name_lines, rusisms, llm, charset, hints=None,
                    fit=None) -> Result:
    """A name with case tables: EN translated as plain text, then declined (see phrase.py)."""
    o = cfg.ollama
    plan = [(o.primary, t) for t in o.temperatures]
    if o.secondary:
        plan.append((o.secondary, SECONDARY_TEMPERATURE))
    prev_error, last_error, model, attempts = None, None, None, 0
    for model, temperature in plan:
        attempts += 1
        try:
            uk, errs, name_failed, extra = _name_attempt(entry, cfg, terms, name_lines, prev_error,
                                                  model, temperature, llm, charset, hints)
        except LlmTimeout as e:
            prev_error, last_error = "timeout", f"timeout ({model}): {e}"
            continue
        except LlmBadResponse as e:
            last_error = f"bad_response ({model}): {e}"
            continue
        if uk is None:
            last_error = _summary(errs)
            # only errors of the name step are hints for the next name prompt
            prev_error = last_error if name_failed else None
            continue
        flags = (soft_flags(entry.en, uk, rusisms, ru=entry.ru,
                            limits=fit.face(entry.archive).limits(entry.archive, entry.en, entry.ru),
                            measure=fit.face(entry.archive).measure) if fit else soft_flags(entry.en, uk, rusisms))
        flags += extra
        return Result("done", uk, attempts, model, flags, list(terms))
    flags = [f"last_error:{last_error}"[:LAST_ERROR_MAX]] if last_error else []
    return Result("failed", None, attempts, model, flags, list(terms))


def _unknown(flags) -> list:
    """Words worth another attempt: unknown to the dictionary, or named by the reviewer."""
    return [f.partition(":")[2] for f in flags
            if f.startswith(UNKNOWN_WORD + ":") or f.startswith(REVIEW_WORD + ":")]


_QUOTED = re.compile(r"«([^«»]{1,40})»")


def review_words(note: str) -> list:
    """The Ukrainian words a reviewer's note quotes as wrong («щелкай»). A tags-check note quotes
    the whole previous translation, which may stay: no words then."""
    if not note or note.startswith("попередній переклад «"):
        return []
    out = []
    for q in _QUOTED.findall(note):
        q = q.strip(" .,!?…:;\"'")
        if _CYRILLIC.search(q) and len(q.split()) <= 4:
            out.append(q)
    return list(dict.fromkeys(out))


def _used_words(words, text) -> list:
    return [w for w in words
            if re.search(r"(?<![\w'’])" + re.escape(w) + r"(?![\w'’])", text, re.I)]


def translate_entry(entry, cfg, glossary, rusisms, llm=chat, charset=None, names=None,
                    series=None, fit=None, plain_only=False) -> Result:
    """Translate one line. Raises LlmUnavailable for an unreachable server or a missing model
    (nothing is decided for the line then); timeouts and bad answers are failed attempts.
    `charset`: allowed output characters (None = no whitelist check).
    `names`: names.tsv entries; the names found in EN go into the prompt.
    `series`: series.tsv words, given to the model as hints (a series word can mean something
    else next to another word); a glossary term covering the same words wins.
    `fit`: fit.Fit, line widths in the game font (None: in characters).
    `plain_only`: translate EN as plain text and place RU's tags by position (songs: the Russian
    song is a different one, its template would pull the model away from EN)."""
    if (_is_empty(entry.en) or _is_empty(entry.ru) or _no_letters(entry.en) or _is_data(entry)
            or _kept_english(entry)):
        return Result("skipped", None, 0, None, [], [])
    if is_song(entry.ru):
        # a tag per sung syllable: translated from EN without them, put back on the UK syllables
        r = translate_entry(replace(entry, en=strip_song(entry.en), ru=strip_song(entry.ru)),
                            cfg, glossary, rusisms, llm, charset, names, series, fit, plain_only=True)
        return replace(r, uk=add_syllable_tags(r.uk)) if r.uk else r
    review = bool(getattr(entry, "review", ""))
    # a line the reviewer rejected often retold the loose RU: when EN carries the same tags, EN
    # itself is the markup template, so no Russian words reach the prompt (tags placed by
    # position instead broke names and colour spans)
    en_template = review and not plain_only and _same_tags(entry.en, entry.ru)
    found = terms_in(visible_text(entry.en), {**(series or {}), **glossary})
    terms = {k: v for k, v in found.items() if k in glossary}
    hints = {k: v for k, v in found.items() if k not in glossary}
    term_keys = list(terms)
    name_lines = prompt_names(visible_text(entry.en), names) if names else {}
    if is_phrase_row(entry.ru):
        return _translate_name(entry, cfg, terms, name_lines, rusisms, llm, charset, hints, fit)
    masked = mask(entry.en if en_template else entry.ru)
    # single-line sources (UI strings) never get line breaks; too_long still flags overflow
    if fit:
        limits, measure = fit.face(entry.archive).limits(entry.archive, entry.en, entry.ru), fit.face(entry.archive).measure
    else:
        limits, measure = line_limits(entry.en, entry.ru), len
    max_len = limits[0] if is_multiline(entry.en, entry.ru) else None
    prev_error, last_error, model = None, None, None
    attempts = 0
    # a translation with words the dictionary does not know (mostly russisms) gets one more try
    # with those words named; the result with fewer of them is kept
    best = None
    plan = _plan(cfg, entry.ru, plain_only)
    if review and not plain_only:   # no tags placed by position on a reviewed line
        plan = [step for step in plan if not step[2]] or plan
    for step, (model, temperature, plain) in enumerate(plan):
        if en_template and step == 1:
            # the EN template failed (measured: 30% of such lines lose all markers vs 11% on the
            # RU one): the remaining attempts carry RU's markup again, with fresh marker numbers
            en_template, masked, prev_error = False, mask(entry.ru), None
        # placeholder errors mean nothing to the tagless plain prompt
        system, user = build_messages(entry, masked, terms, None if plain else prev_error, plain,
                                       name_lines, hints, en_template)
        try:
            answer = llm(cfg.ollama.url, model, system, user, temperature, cfg.ollama.timeout)
        except LlmTimeout as e:
            attempts += 1
            if best is not None:
                return replace(best, attempts=attempts)
            prev_error = "timeout"
            last_error = f"timeout ({model}): {e}"
            continue
        except LlmBadResponse as e:
            # server-side trouble, not the model's mistake: no retry hint for the next attempt
            attempts += 1
            if best is not None:
                return replace(best, attempts=attempts)
            last_error = f"bad_response ({model}): {e}"
            continue
        attempts += 1
        uk, errs = _attempt(entry, masked, answer, plain, charset)
        if uk is not None:
            lost = latin_missing(visible_text(entry.en), visible_text(entry.ru), visible_text(uk))
            if lost:
                uk, errs = None, [f"{LATIN_MISSING}:{', '.join(lost)}"]
            elif en_template:   # the EN template makes an English echo pass the copy check
                ru_latin = set(re.findall(r"[A-Za-z]+", visible_text(entry.ru)))
                extra = [w for w in re.findall(r"[A-Za-z]+", visible_text(uk)) if w not in ru_latin]
                if extra:
                    uk, errs = None, [f"{LATIN_EXTRA}:{', '.join(dict.fromkeys(extra))}"]
        if uk is None:
            if best is not None:
                return replace(best, attempts=attempts)
            prev_error = last_error = _summary(errs)
            continue
        if not is_phrase_list(entry.archive, entry.file, entry.label):   # one phrase per line
            uk = rewrap(uk, max_len, measure)
        uk = restore_edges(uk, visible_text(entry.ru) if plain else masked.text)
        flags = soft_flags(entry.en, uk, rusisms, ru=entry.ru, limits=limits, measure=measure)
        if plain:
            flags.append(AUTO_PLACED)
        known = {w.lower() for v in [*found.values(), *(e.chosen for e in names or [])]
                 for w in re.split(r"[\s.\-]+", v) if w}
        flags += [f"{UNKNOWN_WORD}:{w}" for w in unknown_text_words(visible_text(uk), known)]
        if names:
            flags += [f"name_missing:{n}" for n in
                      missing_special_names(visible_text(entry.en), visible_text(uk), names,
                                            term_keys)]
        flags += [f"{REVIEW_WORD}:{w}" for w in
                  _used_words(review_words(getattr(entry, "review", "")), visible_text(uk))]
        result = Result("done", uk, attempts, model, flags, term_keys)
        unknown = _unknown(flags)
        if best is not None:
            return result if len(unknown) < len(_unknown(best.flags)) else \
                replace(best, attempts=attempts)
        if unknown and step < len(plan) - 1:
            bad = {k: [f.partition(":")[2] for f in flags if f.startswith(k + ":")]
                   for k in (REVIEW_WORD, UNKNOWN_WORD)}
            best, prev_error = result, "; ".join(f"{k}:{', '.join(v)}"
                                                 for k, v in bad.items() if v)
            continue
        return result
    flags = [f"last_error:{last_error}"[:LAST_ERROR_MAX]] if last_error else []
    return Result("failed", None, attempts, model, flags, term_keys)


# ---------------------------------------------------------------- run loop

def _fmt_eta(hours: float) -> str:
    if hours != hours or hours == float("inf"):
        return "?"
    m = int(hours * 60)
    return f"{m // 60}h{m % 60:02d}m"


def _progress(db, selector, processed: int, started: float):
    elapsed = max(time.monotonic() - started, 1e-6)
    rate = processed / elapsed * 3600
    pending = db.counts(selector)["pending"]
    eta = _fmt_eta(pending / rate) if rate > 0 else "?"
    print(f"[run] {processed} lines this run, {rate:.0f} rows/h, {pending} pending, ETA {eta}",
          flush=True)


def with_retry(llm, sleep=time.sleep, delays=RETRY_DELAYS):
    """Wrap an llm call: an unreachable server is retried after each of `delays` seconds (Ctrl+C
    interrupts the wait); timeouts, bad answers and a missing model are raised at once."""
    def call(*args):
        for delay in (*delays, None):
            try:
                return llm(*args)
            except (LlmTimeout, LlmBadResponse, LlmModelMissing):
                raise
            except LlmUnavailable as e:
                if delay is None:
                    raise
                print(f"[run] Ollama unreachable ({e}); retrying in {delay}s (Ctrl+C stops)",
                      flush=True)
                sleep(delay)
    return call


_LOAD = object()


def run(cfg, selector, max_minutes: float | None, llm=chat, sleep=time.sleep,
        charset=_LOAD, priority=None, names_path=NAMES_FILE, series_path=SERIES_FILE,
        critters_path=CRITTERS_FILE, fit_path=FIT_FILE, context=True) -> dict:
    """Translate pending rows of `selector` until done, deadline, Ctrl+C or Ollama failure.

    charset: allowed output characters; by default the corpus whitelist (state/charset.json).
    priority: archives translated first, in this order (see StateDB.next_pending).
    names_path: names.tsv; when it exists its name strings are written first (never sent to the
    model) and the names are listed in the prompts.
    series_path: series.tsv; its words are hints for name strings (archive String) only.
    critters_path: critters.tsv; its reviewed names are glossary terms in name strings and hints
    elsewhere ("fly", "bass" in a dialogue are mostly no animals); glossary.txt wins.
    context: dialogue lines (Talk*) get the speaker and neighbouring lines (scene.py).
    The run is logged in the runs table and state/dashboard.html is refreshed at every progress
    report.
    """
    glossary = load_glossary(cfg.paths.glossary) if Path(cfg.paths.glossary).is_file() else {}
    rusisms = load_rusisms(cfg.paths.rusisms) if Path(cfg.paths.rusisms).is_file() else []
    try:
        series = series_glossary(series_path) if series_path else {}
    except Exception as e:   # a broken series.tsv must not stop the run
        series = {}
        print(f"[run] series skipped: {type(e).__name__}: {e}", flush=True)
    try:
        critters = critters_glossary(critters_path) if critters_path else {}
    except Exception as e:   # same for a broken critters.tsv
        critters = {}
        print(f"[run] critters skipped: {type(e).__name__}: {e}", flush=True)
    item_glossary = {**critters, **glossary}
    fit = load_fit(fit_path) if fit_path else None
    if fit_path and fit is None:
        print(f"[run] {fit_path} missing: line widths counted in characters "
              f"(python -E -m acnhua fit init)", flush=True)
    names = []
    try:
        if names_path and Path(names_path).is_file():
            names = load_names(names_path)
            written, failed = apply_names(cfg.paths.db, names)
            print(f"[run] names: {written} name strings written, {failed} failed", flush=True)
    except Exception as e:   # name rows never reach the model; a bad file must not kill the run
        names = []
        print(f"[run] names skipped: {type(e).__name__}: {e}", flush=True)
    db = StateDB(cfg.paths.db)
    call = with_retry(llm, sleep)
    started = time.monotonic()
    deadline = None if max_minutes is None else started + max_minutes * 60
    processed, last_report = 0, started
    run_id = db.start_run(",".join(selector.archives + selector.file_prefixes))
    reason = "error"
    try:
        if charset is _LOAD:
            charset = load_charset(cfg.paths.db)
        _report(db, cfg, run_id, selector, processed, started)
        try:
            stop = False
            while not stop:
                rows = db.next_pending(selector, BATCH, priority)
                if not rows:
                    reason = "no pending lines left"
                    print(f"[run] {reason}", flush=True)
                    break
                for row in rows:
                    if not db.is_pending(row.id):   # got its twin's translation meanwhile
                        continue
                    try:
                        names_row = row.archive == SERIES_ARCHIVE
                        if context:
                            row.context = scene_context(db, row, names)
                        r = translate_entry(row, cfg, item_glossary if names_row else glossary,
                                            rusisms, llm=call, charset=charset, names=names,
                                            series=series if names_row else critters, fit=fit)
                    except LlmModelMissing as e:
                        reason = "model missing"
                        print(f"[run] {e}; stopping (line {row.archive}/{row.file}:{row.label} "
                              f"stays pending). Check `ollama list` / the model names in "
                              f"config.toml.", flush=True)
                        stop = True
                        break
                    except LlmUnavailable as e:
                        reason = "Ollama unavailable"
                        print(f"[run] Ollama unavailable, stopping (line {row.archive}/"
                              f"{row.file}:{row.label} stays pending): {e}", flush=True)
                        stop = True
                        break
                    except Exception as e:   # one bad line must not stop an unattended run
                        print(f"[run] error on {row.archive}/{row.file}:{row.label}: "
                              f"{type(e).__name__}: {e}", flush=True)
                        r = Result("failed", None, 0, None, [f"error:{type(e).__name__}"], [])
                    if r.status == "failed" and db.has_translation(row.id):
                        # a requeued line (retry pass): a failed retry keeps what it had
                        db.set_status(row.id, "done")
                    else:
                        db.save_result(row.id, r.status, r.uk, r.attempts, r.model, r.flags,
                                       r.terms)
                    if r.status != "failed":    # a failure may be passing: twins try themselves
                        db.copy_to_twins(row.id)
                    processed += 1
                    now = time.monotonic()
                    if processed % PROGRESS_ROWS == 0 or now - last_report >= PROGRESS_SECONDS:
                        _report(db, cfg, run_id, selector, processed, started)
                        last_report = now
                    if deadline is not None and now >= deadline:
                        reason = "time limit"
                        print(f"[run] time limit of {max_minutes} min reached", flush=True)
                        stop = True
                        break
        except KeyboardInterrupt:
            reason = "interrupted"
            print("[run] interrupted; current line not saved, it stays pending", flush=True)
        _progress(db, selector, processed, started)
        return db.counts(selector)
    finally:
        db.end_run(run_id, reason, processed)
        _write_dashboard(cfg)
        db.close()


def _report(db, cfg, run_id, selector, processed, started):
    _progress(db, selector, processed, started)
    db.heartbeat_run(run_id, processed)
    _write_dashboard(cfg)


def _write_dashboard(cfg):
    try:
        write_dashboard(cfg.paths.db)
    except Exception as e:   # the page is a convenience, never a reason to stop a run
        print(f"[run] dashboard not updated: {type(e).__name__}: {e}", flush=True)
