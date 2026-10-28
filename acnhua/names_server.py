"""Local review server for names.tsv: the page, a JSON API, and nothing reachable from outside.

The owner's input is checked here (never trusted from the page); every accepted change is written
to names.tsv at once, atomically. Messages for the owner are Ukrainian.
"""
import json
import re
import threading
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from .llm import LlmBadResponse, LlmModelMissing, LlmTimeout, LlmUnavailable, chat
from .names import _fallback_groups, load_names, save_names
from .names_markup import forms_error, ru_nominative, table_units
from .names_page import PAGE
from .names_propose import _do_forms

_NAME = re.compile("^[Ѐ-ӿ][Ѐ-ӿ'ʼ\\-. ]*$")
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


def _name_error(name) -> str:
    if not isinstance(name, str) or not name.strip():
        return "Назва порожня."
    if re.search(r"[\t\r\n]", name):
        return "У назві не можна ставити табуляцію чи новий рядок."
    if not _NAME.match(name.strip()):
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
        why = _name_error(body["chosen"])
        if why:
            raise Reject(why)
        n.chosen = body["chosen"].strip()
        changed = n.chosen != e.chosen
        source = body.get("source") or ("owner" if changed else e.source)
        if source not in _SOURCES:
            raise Reject("Невідоме джерело назви.")
        n.source = source
        if changed and "forms" not in body:
            n.forms = _fallback_groups(n.ru, n.chosen) if n.ru else []
            n.forms_by = "fallback"
            n.attention = _with_reasons(n.attention, [_missing_word(n)])
    if "forms" in body:
        n.forms = _check_forms(n, body["forms"])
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
        why = _name_error(body["chosen"])
        if why:
            raise Reject(why)
        n.chosen = body["chosen"].strip()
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


def make_server(names_path, cfg, llm=chat, port=0) -> ThreadingHTTPServer:
    lock = threading.Lock()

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

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/":
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/names":
                with lock:
                    self._send(200, [_json(e) for e in load_names(names_path)])
            else:
                self._send(404, {"error": "Такої сторінки немає."})

        def do_POST(self):
            path = unquote(urlsplit(self.path).path)
            prefix = "/api/names/"
            if not path.startswith(prefix):
                return self._send(404, {"error": "Такої сторінки немає."})
            key, regen = path[len(prefix):], False
            if key.endswith("/regen"):
                key, regen = key[:-len("/regen")], True
            try:
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                    body = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    raise Reject("Некоректний запит.")
                if not isinstance(body, dict):
                    raise Reject("Некоректний запит.")
                with lock:
                    entries = load_names(names_path)
                    idx = next((i for i, e in enumerate(entries) if e.key == key), None)
                    if idx is None:
                        raise Reject("Такого імені немає у names.tsv.", 404)
                    if regen:
                        out = regenerate(entries[idx], body, cfg, llm)
                    else:
                        entries[idx] = apply_update(entries[idx], body)
                        save_names(names_path, entries)
                        out = _json(entries[idx])
                self._send(200, out)
            except Reject as r:
                self._send(r.code, {"error": str(r)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server
