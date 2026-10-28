"""Static progress page (state/dashboard.html) rendered from the state DB.

Rewritten by every progress report of a run; the page reloads itself every minute. Whether a run is
still alive is decided in the browser from its last heartbeat, so a page left behind by a run that
was cut off (power loss, closed window) shows it as cut off rather than running.
"""
import json
import os
import sqlite3
from datetime import datetime
from html import escape
from pathlib import Path

STALE_MINUTES = 10   # a slow line with escalation can take a few minutes between heartbeats
RECENT = 20
FAILED = 50
RUNS = 15

ARCHIVE_NOTES = {
    "String": "назви предметів",
    "System": "системні повідомлення",
    "Dialog": "діалогові вікна",
    "TalkSys": "системні розмови",
    "TalkObj": "розмови з об'єктами",
    "Mail": "пошта",
    "TalkSNpc": "особливі персонажі",
    "TalkNNpc": "жителі острова",
    "LayoutMsg": "меню та інтерфейс",
    "Tutorials": "навчання",
    "TalkFtr": "меблі",
}

REASONS = {
    "no pending lines left": "усе перекладено",
    "time limit": "ліміт часу",
    "interrupted": "зупинено вручну",
    "Ollama unavailable": "Ollama недоступна",
    "model missing": "модель не знайдена",
    "error": "помилка програми",
}

CSS = """
:root{--bg:#f6f5f1;--card:#fff;--ink:#1d1d1b;--muted:#6b6a65;--line:#e4e2db;--accent:#2f7d4f;
--accent-soft:#dcefe2;--warn:#b5562a;--warn-soft:#f7e3d8;--run:#2a62b5;--run-soft:#dde7f7}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--card:#21211e;--ink:#ecebe6;--muted:#a09e96;
--line:#33322e;--accent:#6cc28e;--accent-soft:#1f3a2a;--warn:#e98a5f;--warn-soft:#41271b;
--run:#7aa7ec;--run-soft:#1d2a40}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:22px;margin:0}
h2{font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin:32px 0 10px}
.top{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}
.pill{padding:6px 12px;border-radius:999px;font-weight:600}
.pill.running{background:var(--run-soft);color:var(--run)}
.pill.stopped{background:var(--accent-soft);color:var(--accent)}
.pill.cut{background:var(--warn-soft);color:var(--warn)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:16px}
.stat b{display:block;font-size:26px;font-variant-numeric:tabular-nums}
.stat span{color:var(--muted);font-size:13px}
.bar{height:10px;background:var(--line);border-radius:5px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--accent)}
.big .bar{height:14px;margin-top:16px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:13px}
td.n,th.n{text-align:right}
.wrap{overflow-x:auto}
.line{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:10px 0;border-bottom:1px solid var(--line)}
.line:last-child{border-bottom:0}
.line .t{white-space:pre-wrap;overflow-wrap:anywhere}
.line .en{color:var(--muted)}
.meta{grid-column:1/-1;font-size:12px;color:var(--muted)}
.flag{display:inline-block;background:var(--warn-soft);color:var(--warn);border-radius:6px;
padding:0 6px;margin-right:4px;font-size:12px}
.muted{color:var(--muted)}
@media (max-width:640px){.line{grid-template-columns:1fr}}
"""

JS = """
const STALE = %d * 60 * 1000;
const fmt = d => d.toLocaleString('uk-UA', {day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'});
document.querySelectorAll('time[datetime]').forEach(t => { t.textContent = fmt(new Date(t.getAttribute('datetime'))); });
const fresh = hb => Date.now() - new Date(hb).getTime() < STALE;
document.querySelectorAll('[data-heartbeat]').forEach(el => {
  if (el.dataset.ended) return;
  const alive = fresh(el.dataset.heartbeat);
  const when = fmt(new Date(el.dataset.heartbeat));
  if (el.classList.contains('pill')) {
    el.classList.add(alive ? 'running' : 'cut');
    el.textContent = alive ? 'Працює' : 'Обірвано о ' + when;
  } else {
    el.textContent = alive ? 'працює' : 'обірвано (світло або закрите вікно)';
  }
});
""" % STALE_MINUTES


def _time(iso):
    return f'<time datetime="{escape(iso)}">{escape(iso[:16].replace("T", " "))}</time>' if iso else ""


def _num(n):
    return f"{n:,}".replace(",", " ")


def _pct(a, b):
    return 0.0 if not b else 100.0 * a / b


def _seconds(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()


def _eta(hours):
    if hours is None:
        return "—"
    if hours >= 48:
        return f"≈{hours / 24:.0f} діб роботи"
    return f"≈{int(hours)} год {int(hours * 60) % 60:02d} хв роботи"


def _flags(raw):
    try:
        return json.loads(raw or "[]")
    except ValueError:
        return []


def _glossary_card() -> str:
    """Progress of names.tsv (read from the current directory); empty when there is none."""
    from .names import NAMES_FILE, load_names
    if not Path(NAMES_FILE).exists():
        return ""
    try:
        names = load_names(NAMES_FILE)
    except Exception:
        return ('<div class="card" style="margin-top:16px"><b>Глосарій імен</b> '
                '<span class="muted">не вдалося прочитати names.tsv</span></div>')
    stats = (
        (f"{_num(sum(e.reviewed for e in names))} з {_num(len(names))}", "переглянуто"),
        (_num(sum(e.pun == "" or not e.base for e in names)), "чекають пропозицій від lapa"),
        (_num(sum(e.pun not in ("", "-") for e in names)), "з жартівливим варіантом"),
        (_num(sum(bool(e.attention) for e in names)), "потребують уваги"))
    out = ['<div class="card" style="margin-top:16px"><b>Глосарій імен</b> '
           '<span class="muted">переглядати: глосарій.cmd</span><div class="stats">']
    for value, label in stats:
        out.append(f'<div class="stat"><b>{escape(value)}</b><span>{escape(label)}</span></div>')
    out.append("</div></div>")
    return "".join(out)


def render(db_path) -> str:
    con = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        return _render(con)
    finally:
        con.close()


def _render(con) -> str:
    per = {}
    for archive, status, n in con.execute(
            "SELECT archive, status, COUNT(*) FROM lines GROUP BY archive, status"):
        per.setdefault(archive, {"pending": 0, "done": 0, "failed": 0, "skipped": 0})[status] = n
    tot = {k: sum(c[k] for c in per.values()) for k in ("pending", "done", "failed", "skipped")}
    work = tot["pending"] + tot["done"] + tot["failed"]
    runs = [dict(zip(("id", "scope", "started", "heartbeat", "ended", "reason", "processed"), r))
            for r in con.execute("SELECT id,scope,started,heartbeat,ended,reason,processed "
                                 "FROM runs ORDER BY id DESC LIMIT ?", (RUNS,))]
    rate = None
    for r in runs:   # speed of the latest run that ran long enough to measure
        secs = _seconds(r["started"], r["heartbeat"])
        if secs >= 300 and r["processed"]:
            rate = r["processed"] / secs * 3600
            break
    eta = tot["pending"] / rate if rate else None

    out = ['<!doctype html><html lang="uk"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width,initial-scale=1">',
           '<meta http-equiv="refresh" content="60">',
           '<title>ACNH українізатор</title>', f"<style>{CSS}</style></head><body><main>"]

    out.append('<div class="top"><h1>ACNH українізатор</h1>')
    if runs and not runs[0]["ended"]:
        out.append(f'<span class="pill" data-heartbeat="{escape(runs[0]["heartbeat"])}">…</span>')
    elif runs:
        why = REASONS.get(runs[0]["reason"], runs[0]["reason"] or "")
        out.append(f'<span class="pill stopped" data-heartbeat="{escape(runs[0]["heartbeat"])}" '
                   f'data-ended="1">Зупинено: {escape(why)}</span>')
    else:
        out.append('<span class="pill stopped">Ще не запускався</span>')
    out.append("</div>")

    out.append('<div class="card big" style="margin-top:16px">')
    out.append(f'<div><b style="font-size:30px">{_pct(tot["done"], work):.1f}%</b> '
               f'<span class="muted">перекладено {_num(tot["done"])} з {_num(work)} рядків</span></div>')
    out.append(f'<div class="bar"><i style="width:{_pct(tot["done"], work):.2f}%"></i></div>')
    out.append('<div class="stats">')
    for label, value in (("у черзі", _num(tot["pending"])),
                         ("не вдалося", _num(tot["failed"])),
                         ("пропущено (лише теги)", _num(tot["skipped"])),
                         ("рядків/год (останній запуск)", f"{rate:.0f}" if rate else "—"),
                         ("лишилось", _eta(eta))):
        out.append(f'<div class="stat"><b>{escape(value)}</b><span>{escape(label)}</span></div>')
    out.append("</div></div>")
    out.append(_glossary_card())

    out.append('<h2>Архіви</h2><div class="card wrap"><table><tr><th>Архів</th><th>Що це</th>'
               '<th class="n">Готово</th><th class="n">У черзі</th><th class="n">Не вдалося</th>'
               '<th style="width:22%">Прогрес</th></tr>')
    order = list(ARCHIVE_NOTES) + sorted(a for a in per if a not in ARCHIVE_NOTES)
    for a in (a for a in order if a in per):
        c = per[a]
        w = c["pending"] + c["done"] + c["failed"]
        out.append(f'<tr><td>{escape(a)}</td><td class="muted">{escape(ARCHIVE_NOTES.get(a, ""))}</td>'
                   f'<td class="n">{_num(c["done"])}</td><td class="n">{_num(c["pending"])}</td>'
                   f'<td class="n">{_num(c["failed"])}</td>'
                   f'<td><div class="bar"><i style="width:{_pct(c["done"], w):.2f}%"></i></div></td></tr>')
    out.append("</table></div>")

    out.append('<h2>Запуски</h2><div class="card wrap"><table><tr><th>Старт</th>'
               '<th>Останній сигнал</th><th class="n">Рядків</th><th>Чим закінчився</th></tr>')
    for r in runs:
        if r["ended"]:
            end = escape(REASONS.get(r["reason"], r["reason"] or ""))
        else:
            end = f'<span data-heartbeat="{escape(r["heartbeat"])}">…</span>'
        out.append(f'<tr><td>{_time(r["started"])}</td><td>{_time(r["heartbeat"])}</td>'
                   f'<td class="n">{_num(r["processed"])}</td><td>{end}</td></tr>')
    if not runs:
        out.append('<tr><td colspan="4" class="muted">поки порожньо</td></tr>')
    out.append("</table></div>")

    out.append('<h2>Останні переклади</h2><div class="card">')
    for archive, file, label, en, uk, flags, model, updated in con.execute(
            "SELECT archive,file,label,en,uk,flags,model,updated FROM lines WHERE status='done' "
            "ORDER BY updated DESC, id DESC LIMIT ?", (RECENT,)):
        fl = "".join(f'<span class="flag">{escape(f)}</span>' for f in _flags(flags))
        out.append(f'<div class="line"><div class="t en">{escape(en)}</div><div class="t">{escape(uk or "")}</div>'
                   f'<div class="meta">{escape(archive)}/{escape(file)} · {escape(label)} · '
                   f'{escape(model or "")} · {_time(updated)} {fl}</div></div>')
    out.append("</div>")

    flag_counts = {}
    for (flags,) in con.execute("SELECT flags FROM lines WHERE status='done'"):
        for f in _flags(flags):
            key = f.split(":", 1)[0]
            flag_counts[key] = flag_counts.get(key, 0) + 1
    out.append('<h2>Позначки в готових рядках</h2><div class="card wrap"><table>'
               '<tr><th>Позначка</th><th class="n">Рядків</th></tr>')
    for f, n in sorted(flag_counts.items(), key=lambda x: -x[1]):
        out.append(f'<tr><td>{escape(f)}</td><td class="n">{_num(n)}</td></tr>')
    if not flag_counts:
        out.append('<tr><td colspan="2" class="muted">немає</td></tr>')
    out.append("</table></div>")

    out.append(f'<h2>Не вдалося (останні {FAILED})</h2><div class="card">')
    any_failed = False
    for archive, file, label, en, flags, updated in con.execute(
            "SELECT archive,file,label,en,flags,updated FROM lines WHERE status='failed' "
            "ORDER BY updated DESC, id DESC LIMIT ?", (FAILED,)):
        any_failed = True
        fl = "".join(f'<span class="flag">{escape(f)}</span>' for f in _flags(flags))
        out.append(f'<div class="line"><div class="t en" style="grid-column:1/-1">{escape(en)}</div>'
                   f'<div class="meta">{escape(archive)}/{escape(file)} · {escape(label)} · '
                   f'{_time(updated)} {fl}</div></div>')
    if not any_failed:
        out.append('<span class="muted">немає</span>')
    out.append("</div>")

    out.append(f"<script>{JS}</script></main></body></html>")
    return "\n".join(out)


def write_dashboard(db_path) -> Path:
    """Render next to the DB as dashboard.html (atomic replace). Returns the path."""
    out = Path(db_path).parent / "dashboard.html"
    tmp = out.with_suffix(".html.tmp")
    tmp.write_text(render(db_path), encoding="utf-8")
    os.replace(tmp, out)
    return out
