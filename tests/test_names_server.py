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
    for body in ({"chosen": "Bazikus"}, {"chosen": "Рыжик"}, {"chosen": "Ѣлка"},
                 {"chosen": ""}, {"chosen": "  "}, {"chosen": "Ба\tзікус"},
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


def _raw(server, method, p, body=None, headers=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
    h = {"Host": f"127.0.0.1:{server.server_address[1]}"}
    h.update(headers or {})
    c.putrequest(method, p, skip_host=True, skip_accept_encoding=True)
    if body is not None and "Content-Length" not in h:
        h["Content-Length"] = str(len(body))
    for k, v in h.items():
        c.putheader(k, v)
    c.endheaders(body if body and int(h.get("Content-Length", 0)) == len(body) else None)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data, r


_P = "/api/names/" + urllib.parse.quote(KEY, safe="")


def test_foreign_host_origin_and_content_type_rejected(srv):
    server, path, _ = srv
    before = path.read_bytes()
    js = {"Content-Type": "application/json"}
    body = json.dumps({"reviewed": True}).encode()
    assert _raw(server, "GET", "/api/names", headers={"Host": "evil.example:80"})[0] == 403
    assert _raw(server, "POST", _P, body, {**js, "Host": "evil.example:80"})[0] == 403
    assert _raw(server, "POST", _P, body, {**js, "Origin": "http://evil.example"})[0] == 403
    assert _raw(server, "POST", _P, body, {"Content-Type": "text/plain"})[0] in (403, 415)
    assert _raw(server, "POST", _P, body)[0] in (403, 415)
    assert path.read_bytes() == before
    st, _, r = _raw(server, "POST", _P, body,
                    {**js, "Origin": f"http://localhost:{server.server_address[1]}"})
    assert st == 200 and r.getheader("Access-Control-Allow-Origin") is None
    assert _raw(server, "OPTIONS", _P)[2].getheader("Access-Control-Allow-Origin") is None


def test_save_failure_is_a_message(srv, monkeypatch):
    import acnhua.names_server as ns
    server, path, _ = srv
    before = path.read_bytes()

    def boom(*a):
        (path.parent / "names.tsv.tmp").write_bytes(b"x")
        raise PermissionError("locked")
    monkeypatch.setattr(ns, "save_names", boom)
    code, e = _post(server, KEY, {"reviewed": True})
    assert code == 500 and "Excel" in e["error"]
    assert path.read_bytes() == before and not (path.parent / "names.tsv.tmp").exists()


def test_load_failure_is_a_message(srv, monkeypatch):
    import acnhua.names_server as ns
    monkeypatch.setattr(ns, "load_names", lambda p: (_ for _ in ()).throw(PermissionError("x")))
    code, e = _call(srv[0], "/api/names")
    assert code == 500 and e["error"]


def test_apostrophes_normalised(srv):
    server, path, _ = srv
    code, e = _post(server, KEY, {"chosen": "Зіʼв’яз"})
    assert code == 200 and e["chosen"] == "Зі'в'яз"
    assert e["forms"][0][0] == "Зі'в'яз" and not e["attention"]
    code, e = _post(server, KEY, {"forms": [["Зі’в'яз", "Зі'в'яза", "Зі'в'язу", "Зі'в'яза"]]})
    assert code == 200 and e["forms"][0][0] == "Зі'в'яз"


def test_bad_content_length(srv):
    server = srv[0]
    js = {"Content-Type": "application/json"}
    assert _raw(server, "POST", _P, b"", {**js, "Content-Length": "-5"})[0] == 400
    assert _raw(server, "POST", _P, b"", {**js, "Content-Length": "abc"})[0] == 400
    assert _raw(server, "POST", _P, b"", {**js, "Content-Length": str(2 << 20)})[0] == 400


def test_regen_does_not_hold_the_lock(tmp_path):
    started, release = threading.Event(), threading.Event()

    class Slow(FakeLlm):
        def __call__(self, *a):
            started.set()
            release.wait(5)
            return super().__call__(*a)
    path = tmp_path / "names.tsv"
    save_names(path, [_e(KEY, "Blathers", "Блезерс" + M, "Блезерс",
                         forms=[["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]])])
    server = make_server(path, _cfg(tmp_path), llm=Slow("Блезерс|Блезерса|Блезерсу|Блезерса"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    t = threading.Thread(target=lambda: _post(server, KEY, {}, "/regen"), daemon=True)
    try:
        t.start()
        assert started.wait(5)
        assert _call(server, "/api/names")[0] == 200     # answered while the model is busy
    finally:
        release.set()
        t.join(5)
        server.shutdown()
        server.server_close()


def test_wrong_encoding_is_named(srv):
    server, path, _ = srv
    path.write_bytes(b"key\ten\n\x98\x98\tx\n")
    code, e = _call(server, "/api/names")
    assert code == 500 and "кодуван" in e["error"] and "іншій програмі" not in e["error"]
    code, e = _post(server, KEY, {"reviewed": True})
    assert code == 500 and "кодуван" in e["error"]


def test_busy_port_is_not_shared(srv):
    from acnhua.names_server import page_running
    server, path, _ = srv
    with pytest.raises(OSError):
        make_server(path, _cfg(path.parent), port=server.server_address[1])
    assert page_running(server.server_address[1])


def test_page_running_false_on_free_port(tmp_path):
    from acnhua.names_server import page_running
    s = make_server(tmp_path / "names.tsv", _cfg(tmp_path), port=0)
    port = s.server_address[1]
    s.server_close()
    assert not page_running(port)


@pytest.fixture
def srv_series(tmp_path):
    from acnhua.series import SeriesEntry, save_series
    names = tmp_path / "names.tsv"
    save_names(names, [])
    series = tmp_path / "series.tsv"
    save_series(series, [SeriesEntry("frostfern", 4, "frostfern bed", "кровать", "морозний",
                                     "морозний", True, False),
                         SeriesEntry("zap & zing", 3, "", "", "", "", True, False)])
    server = make_server(names, _cfg(tmp_path), llm=FakeLlm("x"), port=0, series_path=series)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, series
    server.shutdown()
    server.server_close()


def test_series_page_list_and_update(srv_series):
    from acnhua.series import load_series
    server, series = srv_series
    with urllib.request.urlopen(_url(server, "/series")) as r:
        assert "Глосарій серій" in r.read().decode("utf-8")
    code, got = _call(server, "/api/series")
    assert code == 200 and [g["term"] for g in got] == ["frostfern", "zap & zing"]
    p = "/api/series/" + urllib.parse.quote("zap & zing", safe="")
    code, e = _call(server, p, {"chosen": "  Зап і Зінг ", "reviewed": True})
    assert code == 200 and e["chosen"] == "Зап і Зінг" and e["reviewed"] is True
    code, e = _call(server, "/api/series/frostfern", {"use": False})
    assert code == 200 and e["use"] is False
    by = {s.term: s for s in load_series(series)}
    assert by["zap & zing"].chosen == "Зап і Зінг" and by["frostfern"].use is False


def test_series_rejects_bad_input(srv_series):
    server, series = srv_series
    before = series.read_bytes()
    for body in ({"chosen": "морозный"}, {"chosen": "123"}, {"chosen": "a|b"},
                 {"chosen": "х" * 41}, {"use": "так"}, {"reviewed": 1}):
        code, _ = _call(server, "/api/series/frostfern", body)
        assert code == 400, body
    assert _call(server, "/api/series/nope", {"reviewed": True})[0] == 404
    assert series.read_bytes() == before


def test_critters_page_list_and_update(tmp_path):
    from acnhua.series import SeriesEntry, load_series, save_series
    names, critters = tmp_path / "names.tsv", tmp_path / "critters.tsv"
    save_names(names, [])
    save_series(critters, [SeriesEntry("frost moth", 0, "джерел немає", "морозная моль", "x",
                                       "морозна міль", True, False)])
    server = make_server(names, _cfg(tmp_path), llm=FakeLlm("x"), port=0,
                         series_path=tmp_path / "series.tsv", critters_path=critters)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(_url(server, "/critters")) as r:
            assert "Тварини" in r.read().decode("utf-8")
        code, got = _call(server, "/api/critters")
        assert code == 200 and got[0]["term"] == "frost moth"
        p = "/api/critters/" + urllib.parse.quote("frost moth", safe="")
        code, e = _call(server, p, {"chosen": "морозний метелик", "reviewed": True})
        assert code == 200 and load_series(critters)[0].chosen == "морозний метелик"
        assert _call(server, "/api/critters/nope", {"reviewed": True})[0] == 404
        assert _call(server, "/api/other/frost", {"reviewed": True})[0] == 404
    finally:
        server.shutdown()
        server.server_close()
