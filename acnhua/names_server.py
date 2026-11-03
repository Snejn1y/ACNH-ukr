"""Local review server for names.tsv: the page, a JSON API, and nothing reachable from outside.

The owner's input is checked here (never trusted from the page); every accepted change is written
to names.tsv at once, atomically. Messages for the owner are Ukrainian.
"""
import json
import re
import socket
import threading
import urllib.request
from pathlib import Path
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from .llm import LlmBadResponse, LlmModelMissing, LlmTimeout, LlmUnavailable
from .names import NamesFileError, _fallback_groups, load_names, save_names
from .names_markup import forms_error, ru_nominative, table_units, uk_name
from .names_page import PAGE
from .names_propose import _do_forms, one_line_chat
from .series import SERIES_FILE, _ok as series_ok, load_series, save_series
from .series_page import CRITTERS_PAGE, FIXES_PAGE, PAGE as SERIES_PAGE
from .critters import CRITTERS_FILE
from .review import OWNER_FILE

_SOURCES = ("base", "pun", "owner", "glossary")
_FORMS_BY = ("model", "fallback")
_OWN_REASONS = ("forms_fallback", "name_words")
_WHY = {"the nominative differs": "перша форма має бути самим словом",
        "the forms have no common": "форми не схожі на відмінки одного слова",
        "bad characters": "у формах є зайві символи"}


class Reject(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


MAX_BODY = 1 << 20


def _apos(v):
    """Typewriter and Ukrainian-layout apostrophes become the plain ' the checks know."""
    return v.replace("ʼ", "'").replace("’", "'") if isinstance(v, str) else v


def _name_error(name) -> str:
    if not isinstance(name, str) or not name.strip():
        return "Назва порожня."
    if re.search(r"[\t\r\n]", name):
        return "У назві не можна ставити табуляцію чи новий рядок."
    if not uk_name(name.strip()):
        return "Назва має складатися лише з українських літер (можна ' - . і пробіл)."
    return ""


def _why(reason: str) -> str:
    for start, text in _WHY.items():
        if reason.startswith(start):
            return text
    return "має бути 4 форми: називний, знахідний, давальний, родовий"


def _reasons(attention: str) -> list:
    return [a for a in attention.split("; ") if a]


def _with_reasons(attention: str, add: list) -> str:
    keep = [a for a in _reasons(attention) if a.split(":", 1)[0] not in _OWN_REASONS]
    return "; ".join(keep + [a for a in add if a])


def _missing_word(e) -> str:
    spans = table_units(e.ru, e.chosen) if e.ru else []
    return "name_words: fewer words than case tables" if None in spans else ""


def _words(e) -> list:
    spans = table_units(e.ru, e.chosen) if e.ru and e.chosen else []
    return [e.chosen[s[0]:s[1]] if s else None for s in spans]


def _json(e) -> dict:
    d = asdict(e)
    d["words"] = _words(e)
    d["ru_visible"] = ru_nominative(e.ru) if e.ru else ""
    return d


def _check_forms(e, forms) -> list:
    """The owner's case tables, validated against the words of e.chosen."""
    spans = table_units(e.ru, e.chosen) if e.ru else []
    if not isinstance(forms, list) or len(forms) != len(spans) \
            or any(not isinstance(g, list) or any(not isinstance(f, str) for f in g) for g in forms):
        raise Reject(f"Таблиць відмінків має бути {len(spans)}.")
    out = []
    for span, group in zip(spans, forms):
        group = [f.strip() for f in group]
        if span is None:
            if group:
                raise Reject("У цьому імені немає слова для таблиці відмінків.")
        else:
            word = e.chosen[span[0]:span[1]]
            why = forms_error(word, group)
            if why:
                raise Reject(f"Відмінки слова «{word}» не підходять: {_why(why)}.")
        out.append(group)
    return out


def _fallback_error(e) -> str:
    """Attention text when the rule-based forms do not pass the same checks as the owner's."""
    try:
        _check_forms(e, e.forms)
    except Reject as r:
        return f"forms_fallback: {r}"
    return ""


def apply_update(e, body):
    """A changed copy of entry `e`, or Reject."""
    n = replace(e, forms=[list(g) for g in e.forms])
    if "gender" in body:
        if body["gender"] not in ("m", "f", ""):
            raise Reject("Рід має бути чоловічий, жіночий або невизначений.")
        n.gender = body["gender"]
    if "reviewed" in body:
        if not isinstance(body["reviewed"], bool):
            raise Reject("Позначка «Переглянуто» має бути так або ні.")
        n.reviewed = body["reviewed"]
    changed = False
    if "chosen" in body:
        why = _name_error(_apos(body["chosen"]))
        if why:
            raise Reject(why)
        n.chosen = _apos(body["chosen"]).strip()
        changed = n.chosen != e.chosen
        source = body.get("source") or ("owner" if changed else e.source)
        if source not in _SOURCES:
            raise Reject("Невідоме джерело назви.")
        n.source = source
        if changed and "forms" not in body:
            n.forms = _fallback_groups(n.ru, n.chosen) if n.ru else []
            n.forms_by = "fallback"
            n.attention = _with_reasons(n.attention, [_missing_word(n), _fallback_error(n)])
    if "forms" in body:
        forms = body["forms"]
        if isinstance(forms, list):
            forms = [[_apos(f) for f in g] if isinstance(g, list) else g for g in forms]
        n.forms = _check_forms(n, forms)
        by = body.get("forms_by")
        n.forms_by = by if by in _FORMS_BY else "owner"
        extra = body.get("attention") if n.forms_by != "owner" else ""
        n.attention = _with_reasons(n.attention, [extra if isinstance(extra, str) else "",
                                                  _missing_word(n)])
    return n


def regenerate(e, body, cfg, llm):
    """Model forms for the name (current, or `body["chosen"]` not saved yet). Not written."""
    n = replace(e, forms=[], attention="")
    if body.get("chosen") is not None:
        why = _name_error(_apos(body["chosen"]))
        if why:
            raise Reject(why)
        n.chosen = _apos(body["chosen"]).strip()
    if body.get("gender") in ("m", "f", ""):
        n.gender = body["gender"]
    n.forms = _fallback_groups(n.ru, n.chosen) if n.ru else []
    try:
        _do_forms(n, cfg, llm)
    except LlmModelMissing:
        raise Reject("Модель не знайдена в Ollama. Перевірте config.toml.", 503)
    except (LlmUnavailable, LlmTimeout, LlmBadResponse):
        raise Reject("Модель зараз не відповідає. Запустіть Ollama і спробуйте ще раз.", 503)
    forms_attention = n.attention
    n.attention = _with_reasons(e.attention, [forms_attention, _missing_word(n)])
    out = _json(n)
    out["forms_attention"] = forms_attention
    return out


def series_update(e, body, long_names=False):
    """A series entry with the owner's change applied; Reject on bad input."""
    e = replace(e)
    if "chosen" in body:
        v = body["chosen"]
        if not isinstance(v, str):
            raise Reject("Некоректний запит.")
        v = " ".join(_apos(v).split())
        if v and not series_ok(v[:40] if long_names else v):
            raise Reject("Назва має бути українськими літерами, до 40 символів, без «|» і дужок.")
        e.chosen = v
    for k in ("use", "reviewed"):
        if k in body:
            if not isinstance(body[k], bool):
                raise Reject("Некоректний запит.")
            setattr(e, k, body[k])
    return e


def make_server(names_path, cfg, llm=one_line_chat, port=0,
                series_path=SERIES_FILE, critters_path=CRITTERS_FILE,
                fixes_path=OWNER_FILE) -> ThreadingHTTPServer:
    lock = threading.Lock()
    # word lists with the series.tsv columns: kind -> (file, page, what is missing on POST)
    lists = {"series": (series_path, SERIES_PAGE, "Такої серії немає у series.tsv."),
             "critters": (critters_path, CRITTERS_PAGE, "Такої тварини немає у critters.tsv."),
             "fixes": (fixes_path, FIXES_PAGE, "Такої назви немає у review_owner.tsv.")}
    save_failed = ("Не вдалося зберегти names.tsv — можливо, він відкритий в іншій програмі "
                   "(Excel). Закрий його і спробуй ще раз.")
    load_failed = "Не вдалося прочитати names.tsv — можливо, він відкритий в іншій програмі."
    bad_encoding = ("Не вдалося прочитати names.tsv: неправильне кодування файлу. Збережи його "
                    "як «Текст Юнікод» або UTF-8 і онови сторінку.")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, payload, ctype="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(
                payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self, post) -> None:
            """Only this page may talk to the server: not other sites, not DNS rebinding."""
            ok = {f"127.0.0.1:{self.server.server_address[1]}",
                  f"localhost:{self.server.server_address[1]}"}
            if self.headers.get("Host") not in ok:
                raise Reject("Запит відхилено: невідомий адрес сервера.", 403)
            origin = self.headers.get("Origin")
            if origin is not None and origin not in {f"http://{h}" for h in ok}:
                raise Reject("Запит відхилено: він надійшов з іншого сайту.", 403)
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if post and ctype != "application/json":
                raise Reject("Запит відхилено: потрібен JSON.", 415)

        def _tmp_cleanup(self):
            try:
                Path(str(names_path) + ".tmp").unlink()
            except OSError:
                pass

        def do_GET(self):
            try:
                self._guard(False)
                path = urlsplit(self.path).path
                if path == "/":
                    self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                elif path[1:] in lists:
                    self._send(200, lists[path[1:]][1].encode("utf-8"), "text/html; charset=utf-8")
                elif path.startswith("/api/") and path[5:] in lists:
                    with lock:
                        out = [asdict(e) for e in load_series(lists[path[5:]][0])]
                    self._send(200, out)
                elif path == "/api/names":
                    with lock:
                        out = [_json(e) for e in load_names(names_path)]
                    self._send(200, out)
                else:
                    self._send(404, {"error": "Такої сторінки немає."})
            except Reject as r:
                self._send(r.code, {"error": str(r)})
            except NamesFileError:
                self._send(500, {"error": bad_encoding})
            except Exception:
                self._send(500, {"error": load_failed})

        def do_POST(self):
            saving = False
            try:
                self._guard(True)
                path = unquote(urlsplit(self.path).path)
                prefix = "/api/names/"
                kind = path.split("/")[2] if path.count("/") >= 3 else ""
                series = kind in lists and path.startswith(f"/api/{kind}/")
                if not path.startswith(prefix) and not series:
                    raise Reject("Такої сторінки немає.", 404)
                key, regen = path[len(prefix):], False
                if key.endswith("/regen"):
                    key, regen = key[:-len("/regen")], True
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    size = -1
                if not 0 <= size <= MAX_BODY:
                    raise Reject("Некоректний запит.")
                try:
                    body = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    raise Reject("Некоректний запит.")
                if not isinstance(body, dict):
                    raise Reject("Некоректний запит.")
                if series:
                    term = path[len(f"/api/{kind}/"):]
                    list_path, _, missing = lists[kind]
                    with lock:
                        items = load_series(list_path)
                        idx = next((i for i, e in enumerate(items) if e.term == term), None)
                        if idx is None:
                            raise Reject(missing, 404)
                        items[idx] = series_update(items[idx], body, kind == "fixes")
                        saving = True
                        save_series(list_path, items)
                        saving = False
                    self._send(200, asdict(items[idx]))
                    return
                with lock:
                    entries = load_names(names_path)
                    idx = next((i for i, e in enumerate(entries) if e.key == key), None)
                    if idx is None:
                        raise Reject("Такого імені немає у names.tsv.", 404)
                    if not regen:
                        entries[idx] = apply_update(entries[idx], body)
                        saving = True
                        save_names(names_path, entries)
                        saving = False
                        out = _json(entries[idx])
                    else:
                        entry = entries[idx]
                if regen:   # the model can be slow: other requests must not wait for it
                    out = regenerate(entry, body, cfg, llm)
                self._send(200, out)
            except Reject as r:
                self._send(r.code, {"error": str(r)})
            except NamesFileError:
                self._send(500, {"error": bad_encoding})
            except Exception:
                self._tmp_cleanup()
                self._send(500, {"error": save_failed if saving else load_failed})

    return _Server(("127.0.0.1", port), Handler)


class _Server(ThreadingHTTPServer):
    """One page per port: a second `names serve` must fail to bind, not share the port."""
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):   # Windows: no one else may bind it either
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


PAGE_MARK = "<title>Глосарій імен</title>"


def page_running(port, timeout=2.0) -> bool:
    """True when the name review page answers on 127.0.0.1:`port`."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy
        with opener.open(f"http://127.0.0.1:{port}/", timeout=timeout) as r:
            return r.status == 200 and PAGE_MARK in r.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return False
