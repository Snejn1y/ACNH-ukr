import io
import json
import urllib.error
import urllib.request

import pytest

from acnhua import llm as llm_mod
from acnhua.llm import (NUM_CTX, LlmBadResponse, LlmModelMissing, LlmTimeout, LlmUnavailable,
                        api_base, chat, num_predict)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_urlopen(monkeypatch, body=None, exc=None):
    seen = {}

    def urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data.decode("utf-8"))
        seen["timeout"] = timeout
        if exc is not None:
            raise exc
        return _Resp(body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return seen


def _ok(content, **extra):
    return {"model": "m", "message": {"role": "assistant", "content": content}, "done": True,
            "done_reason": "stop", **extra}


def test_api_base():
    assert api_base("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
    assert api_base("http://127.0.0.1:11434/v1/") == "http://127.0.0.1:11434"
    assert api_base("http://127.0.0.1:11434") == "http://127.0.0.1:11434"


def test_num_predict_formula():
    assert num_predict("") == 200
    assert num_predict("x" * 100) == 350


def test_chat_native_request_and_answer(monkeypatch):
    seen = _fake_urlopen(monkeypatch, _ok("<think>hm</think>  Привіт!\n"))
    out = chat("http://h:11434/v1", "lapa-iq4", "SYS", "USER" * 10, 0.5, 7)
    assert out == "Привіт!"
    assert seen["url"] == "http://h:11434/api/chat"
    b = seen["body"]
    assert b["model"] == "lapa-iq4" and b["stream"] is False and b["think"] is False
    assert b["messages"] == [{"role": "system", "content": "SYS"},
                             {"role": "user", "content": "USER" * 10}]
    assert b["options"] == {"num_ctx": NUM_CTX, "num_predict": num_predict("USER" * 10),
                            "temperature": 0.5}
    assert seen["timeout"] == 7


def test_chat_stop_sequences(monkeypatch):
    seen = _fake_urlopen(monkeypatch, _ok("Ім'я"))
    chat("http://h:11434", "m", "S", "U", 0.3, 5, stop=["\n"])
    assert seen["body"]["options"]["stop"] == ["\n"]


def _http_error(code, body=b'{"error":"x"}'):
    return urllib.error.HTTPError("http://h/api/chat", code, "err", {}, io.BytesIO(body))


def test_chat_404_is_model_missing(monkeypatch):
    _fake_urlopen(monkeypatch, exc=_http_error(404, b'{"error":"model \'lapa\' not found"}'))
    with pytest.raises(LlmModelMissing) as ei:
        chat("http://h/v1", "lapa", "s", "u", 0.2, 1)
    assert "'lapa'" in str(ei.value) and "404" in str(ei.value)


@pytest.mark.parametrize("body", [b"not json", b'{"message": {}}', b'{"choices": []}',
                                  b'{"message": {"content": null}}', b"\xff\xfe"])
def test_chat_malformed_is_bad_response(monkeypatch, body):
    _fake_urlopen(monkeypatch, body)
    with pytest.raises(LlmBadResponse):
        chat("http://h", "m", "s", "u", 0.2, 1)


def test_chat_http_500_and_truncated_are_bad_response(monkeypatch):
    _fake_urlopen(monkeypatch, exc=_http_error(500))
    with pytest.raises(LlmBadResponse) as ei:
        chat("http://h", "m", "s", "u", 0.2, 1)
    assert "HTTP 500" in str(ei.value)
    _fake_urlopen(monkeypatch, _ok("a a a a", done_reason="length"))
    with pytest.raises(LlmBadResponse):
        chat("http://h", "m", "s", "u", 0.2, 1)


def test_chat_unreachable_and_timeout_kinds(monkeypatch):
    _fake_urlopen(monkeypatch, exc=urllib.error.URLError(ConnectionRefusedError("refused")))
    with pytest.raises(LlmUnavailable) as ei:
        chat("http://h", "m", "s", "u", 0.2, 1)
    assert type(ei.value) is LlmUnavailable
    _fake_urlopen(monkeypatch, exc=urllib.error.URLError(TimeoutError("timed out")))
    with pytest.raises(LlmTimeout):
        chat("http://h", "m", "s", "u", 0.2, 1)
    _fake_urlopen(monkeypatch, exc=ConnectionResetError("reset"))
    with pytest.raises(LlmUnavailable) as ei:
        chat("http://h", "m", "s", "u", 0.2, 1)
    assert type(ei.value) is LlmUnavailable
    assert issubclass(LlmBadResponse, LlmUnavailable) and llm_mod.LlmModelMissing
