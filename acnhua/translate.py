"""Per-line translation with model escalation, plain-mode fallback, and the resumable run loop."""
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from .checks import (hard_errors, line_limits, load_rusisms, normalize_apostrophes, soft_flags,
                     visible_text)
from .db import StateDB
from .formats.msbt import markup_to_raw
from .glossary import load_glossary, terms_in
from .llm import LlmTimeout, LlmUnavailable, chat
from .prompt import build_messages
from .tags import Tag, decode_variants, mask, split_markup, unmask
from .wrap import is_multiline, rewrap

BATCH = 20
PLAIN_TEMPERATURE = 0.2
SECONDARY_TEMPERATURE = 0.2
PROGRESS_ROWS = 20
PROGRESS_SECONDS = 60
AUTO_PLACED = "tags_auto_placed"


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


def _has_variant_tags(markup: str) -> bool:
    return any(isinstance(p, Tag) and decode_variants(p) for p in split_markup(markup))


def _plan(cfg, ru: str) -> list:
    """[(model, temperature, plain)] in escalation order."""
    o = cfg.ollama
    plan = [(o.primary, t, False) for t in o.temperatures]
    plan.append((o.secondary, SECONDARY_TEMPERATURE, False))
    has_tags = any(isinstance(p, Tag) for p in split_markup(ru))
    if has_tags and not _has_variant_tags(ru):
        plan.append((o.primary, PLAIN_TEMPERATURE, True))
    return plan


def _summary(errors: list) -> str:
    s = "; ".join(errors)
    return s if len(s) <= 300 else s[:297] + "..."


def _valid_markup(markup: str) -> bool:
    try:
        markup_to_raw(markup)
    except (ValueError, UnicodeEncodeError, struct.error):
        return False
    return True


def _attempt(entry, masked, text: str, plain: bool):
    """(uk_markup | None, errors) for one raw model answer."""
    text = normalize_apostrophes(text)
    if plain:
        errs = hard_errors(text, visible_text(entry.ru))
        if errs:
            return None, errs
        uk = place_tags_plain(entry.ru, text)
        if uk is None:
            return None, ["tags_not_placeable"]
        ru_tags = [p for p in split_markup(entry.ru) if isinstance(p, Tag)]
        uk_tags = [p for p in split_markup(uk) if isinstance(p, Tag)]
        if uk_tags != ru_tags or not _valid_markup(uk):
            return None, ["stray_markup"]
        return uk, []
    errs = hard_errors(text, masked.text)
    if errs:
        return None, errs
    return unmask(text, masked)


def translate_entry(entry, cfg, glossary, rusisms, llm=chat) -> Result:
    """Translate one line. Raises LlmUnavailable (nothing is decided for the line then)."""
    if _is_empty(entry.en) or _is_empty(entry.ru):
        return Result("skipped", None, 0, None, [], [])
    terms = terms_in(visible_text(entry.en), glossary)
    term_keys = list(terms)
    masked = mask(entry.ru)
    # single-line sources (UI strings) never get line breaks; too_long still flags overflow
    max_len = line_limits(entry.en, entry.ru)[0] if is_multiline(entry.en, entry.ru) else None
    prev_error, model = None, None
    attempts = 0
    for model, temperature, plain in _plan(cfg, entry.ru):
        # placeholder errors mean nothing to the tagless plain prompt
        system, user = build_messages(entry, masked, terms, None if plain else prev_error, plain)
        try:
            answer = llm(cfg.ollama.url, model, system, user, temperature, cfg.ollama.timeout)
        except LlmTimeout:
            attempts += 1
            prev_error = "timeout"
            continue
        attempts += 1
        uk, errs = _attempt(entry, masked, answer, plain)
        if uk is None:
            prev_error = _summary(errs)
            continue
        uk = rewrap(uk, max_len)
        flags = soft_flags(entry.en, uk, rusisms, ru=entry.ru)
        if plain:
            flags.append(AUTO_PLACED)
        return Result("done", uk, attempts, model, flags, term_keys)
    return Result("failed", None, attempts, model, [], term_keys)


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


def run(cfg, selector, max_minutes: float | None, llm=chat) -> dict:
    """Translate pending rows of `selector` until done, deadline, Ctrl+C or Ollama failure."""
    glossary = load_glossary(cfg.paths.glossary) if Path(cfg.paths.glossary).is_file() else {}
    rusisms = load_rusisms(cfg.paths.rusisms) if Path(cfg.paths.rusisms).is_file() else []
    db = StateDB(cfg.paths.db)
    started = time.monotonic()
    deadline = None if max_minutes is None else started + max_minutes * 60
    processed, last_report = 0, started
    try:
        try:
            stop = False
            while not stop:
                rows = db.next_pending(selector, BATCH)
                if not rows:
                    print("[run] no pending lines left", flush=True)
                    break
                for row in rows:
                    try:
                        r = translate_entry(row, cfg, glossary, rusisms, llm=llm)
                    except LlmUnavailable as e:
                        print(f"[run] Ollama unavailable, stopping (line {row.archive}/"
                              f"{row.file}:{row.label} stays pending): {e}", flush=True)
                        stop = True
                        break
                    except Exception as e:   # one bad line must not stop an unattended run
                        print(f"[run] error on {row.archive}/{row.file}:{row.label}: "
                              f"{type(e).__name__}: {e}", flush=True)
                        r = Result("failed", None, 0, None, [f"error:{type(e).__name__}"], [])
                    db.save_result(row.id, r.status, r.uk, r.attempts, r.model, r.flags, r.terms)
                    processed += 1
                    now = time.monotonic()
                    if processed % PROGRESS_ROWS == 0 or now - last_report >= PROGRESS_SECONDS:
                        _progress(db, selector, processed, started)
                        last_report = now
                    if deadline is not None and now >= deadline:
                        print(f"[run] time limit of {max_minutes} min reached", flush=True)
                        stop = True
                        break
        except KeyboardInterrupt:
            print("[run] interrupted; current line not saved, it stays pending", flush=True)
        _progress(db, selector, processed, started)
        return db.counts(selector)
    finally:
        db.close()
