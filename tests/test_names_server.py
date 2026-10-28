import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from acnhua.config import Config, Ollama, Paths, Pilot
from acnhua.names import NameEntry, load_names, save_names
from acnhua.names_server import make_server
from acnhua.tags import encode_variants

M = str(encode_variants(50, 22, "", ["", "а", "у", "а"]))
KEY = "Npc/STR_SNpcName|a"
KEY2 = "Npc/STR_SNpcName|two"


class FakeLlm:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, url, model, system, user, temperature, timeout):
        self.calls.append(user)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def _cfg(tmp_path):
    return Config(
        Paths(Path("romfs/Message"), tmp_path / "t.db", tmp_path / "mod",
              tmp_path / "g.txt", tmp_path / "o.tsv", tmp_path / "r.txt"),
        Ollama("http://127.0.0.1:1/v1", 5, "lapa-iq4", "lapa", [0.2]),
        Pilot(["A"], []))


def _e(key, en, ru, base, **kw):
    d = dict(key=key, en=en, ru=ru, base=base, pun="Базікус", pun_reason="від blather",
             chosen=base, source="base", forms=[], forms_by="fallback", gender="m",
             reviewed=False, attention="")
    d.update(kw)
    return NameEntry(**d)


@pytest.fixture
def srv(tmp_path):
    path = tmp_path / "names.tsv"
    save_names(path, [
        _e(KEY, "Blathers", "Блезерс" + M, "Блезерс",
           forms=[["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]]),
        _e(KEY2, "Tom Nook", "Том" + M + " Нук" + M, "Том Нук",
           forms=[["Том", "Тома", "Тому", "Тома"], ["Нук", "Нука", "Нуку", "Нука"]]),
    ])
    llm = FakeLlm("Нукус|Нукуса|Нукусу|Нукуса")
    server = make_server(path, _cfg(tmp_path), llm=llm, port=0)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield server, path, llm
    server.shutdown()
    server.server_close()


def _url(server, p):
    return f"http://127.0.0.1:{server.server_address[1]}{p}"


def _call(server, p, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(_url(server, p), data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as ex:
        return ex.code, json.loads(ex.read())


def _post(server, key, body, suffix=""):
    return _call(server, "/api/names/" + urllib.parse.quote(key, safe="") + suffix, body)


def test_list_and_update_saves_file(srv):
    server, path, _ = srv
    code, names = _call(server, "/api/names")
    assert code == 200 and [n["key"] for n in names] == [KEY, KEY2]
    assert names[0]["words"] == ["Блезерс"] and names[0]["forms"][0][1] == "Блезерса"
    code, e = _post(server, KEY, {"chosen": "Базікус", "source": "owner", "reviewed": True})
    assert code == 200 and e["chosen"] == "Базікус" and e["reviewed"] is True
    got = load_names(path)[0]
    assert (got.chosen, got.source, got.reviewed) == ("Базікус", "owner", True)
    assert got.forms == [["Базікус", "Базікуса", "Базікусу", "Базікуса"]]   # fallback forms follow
    assert got.forms_by == "fallback"


def test_rejects_bad_input(srv):
    server, path, _ = srv
    before = path.read_bytes()
    for body in ({"chosen": "Bazikus"}, {"chosen": ""}, {"chosen": "  "}, {"chosen": "Ба\tзікус"},
                 {"chosen": "Ба\nзікус"}, {"chosen": 5}, {"reviewed": "так"},
                 {"forms": [["Блезерс", "Блезерса"]]},
                 {"forms": [["Інший", "Іншого", "Іншому", "Іншого"]]},
                 {"forms": [["Блезерс", "Bad", "Блезерсу", "Блезерса"]]},
                 {"forms": []}):
        code, e = _post(server, KEY, body)
        assert code == 400 and e["error"], body
        assert any("Ѐ" <= c <= "ӿ" for c in e["error"])     # a Ukrainian message
        assert path.read_bytes() == before
    assert _post(server, "Npc/STR_SNpcName|nope", {"reviewed": True})[0] == 404
    assert path.read_bytes() == before


def test_word_count_mismatch_sets_attention(srv):
    server, path, _ = srv
    code, e = _post(server, KEY2, {"chosen": "Нукус", "source": "owner"})
    assert code == 200 and e["attention"]
    assert e["forms"][0] == []        # the unit RU declined has no word in the new name
    assert e["forms"][1] == ["Нукус", "Нукуса", "Нукусу", "Нукуса"]
    assert load_names(path)[1].attention


def test_regen_uses_model(srv):
    server, path, llm = srv
    before = path.read_bytes()
    code, e = _post(server, KEY, {}, "/regen")
    assert code == 200 and len(llm.calls) == 1
    assert path.read_bytes() == before
    code, e = _post(server, KEY, {"chosen": "Нукус"}, "/regen")
    assert code == 200 and e["chosen"] == "Нукус" and e["forms_by"] == "model"
    assert e["forms"] == [["Нукус", "Нукуса", "Нукусу", "Нукуса"]]
    assert path.read_bytes() == before


def test_regen_model_down_is_a_message(tmp_path):
    from acnhua.llm import LlmUnavailable
    path = tmp_path / "names.tsv"
    save_names(path, [_e(KEY, "Blathers", "Блезерс" + M, "Блезерс",
                         forms=[["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]])])
    server = make_server(path, _cfg(tmp_path), llm=FakeLlm(LlmUnavailable("down")), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        code, e = _post(server, KEY, {}, "/regen")
        assert code == 503 and e["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_owner_forms_marked(srv):
    server, path, _ = srv
    forms = [["Блезерс", "Блезерса", "Блезерсові", "Блезерса"]]
    code, e = _post(server, KEY, {"forms": forms})
    assert code == 200
    got = load_names(path)[0]
    assert got.forms == forms and got.forms_by == "owner"


def test_binds_localhost(srv):
    assert srv[0].server_address[0] == "127.0.0.1"


def test_page_served(srv):
    server = srv[0]
    with urllib.request.urlopen(_url(server, "/")) as r:
        html = r.read().decode("utf-8")
        assert "text/html" in r.headers["Content-Type"]
    assert "<title>" in html and "/api/names" in html and "Переглянуто" in html
