"""Minimal Ollama chat client (native POST /api/chat, no streaming).

Errors:
- LlmUnavailable  — server unreachable (connection refused, reset, DNS); run() retries with
                    backoff, then stops; the line stays pending.
- LlmTimeout      — the server took the request but did not answer in time: a failed attempt.
- LlmBadResponse  — HTTP error other than 404, malformed JSON / shape, answer cut at
                    num_predict: a failed attempt.
- LlmModelMissing — HTTP 404 (model not pulled/created): run() stops, naming the model.
"""
import http.client
import json
import re
import urllib.error
import urllib.request

THINK_RE = re.compile(r"<think>.*?</think>", re.S)

NUM_CTX = 4096


def num_predict(user: str) -> int:
    """Cap on generated tokens: 3/2 x (chars of the user message) + 200.

    The answer is a rewrite of the RU template, which is only a part of the user message (EN,
    marker list and glossary come along), and a token covers at least ~1 character, so a real
    answer stays well below the cap while a model stuck in a loop is cut off early.
    """
    return 3 * len(user) // 2 + 200


class LlmUnavailable(Exception):
    """Ollama cannot be reached."""


class LlmTimeout(LlmUnavailable):
    """The server accepted the request but did not answer within the timeout."""


class LlmBadResponse(LlmUnavailable):
    """The server answered, but not with a usable chat reply (counts as a failed attempt)."""


class LlmModelMissing(LlmUnavailable):
    """HTTP 404: the model is not available in Ollama (stops the run)."""


def api_base(url: str) -> str:
    """Server root from the configured URL (an OpenAI-style `/v1` suffix is dropped)."""
    u = url.rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def _http_detail(e: urllib.error.HTTPError) -> str:
    try:
        body = e.read().decode("utf-8", "replace").strip()
    except Exception:   # the error body is only for the message
        body = ""
    return f": {body[:200]}" if body else ""


def chat(url: str, model: str, system: str, user: str, temperature: float, timeout: float,
         stop: list | None = None) -> str:
    base = api_base(url)
    options = {"num_ctx": NUM_CTX, "num_predict": num_predict(user), "temperature": temperature}
    if stop:
        options["stop"] = stop
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": False,
        "think": False,
        "options": options,
    }).encode("utf-8")
    req = urllib.request.Request(f"{base}/api/chat", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = _http_detail(e)
        if e.code == 404:
            raise LlmModelMissing(f"model {model!r} not found at {base} (HTTP 404{detail})") from e
        raise LlmBadResponse(f"HTTP {e.code}{detail}") from e
    except TimeoutError as e:
        # raised while waiting for / reading the response
        raise LlmTimeout(str(e) or "timeout") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise LlmTimeout(str(e.reason) or "timeout") from e
        raise LlmUnavailable(str(e)) from e
    except http.client.HTTPException as e:
        # IncompleteRead, BadStatusLine...: the server answered garbage
        raise LlmBadResponse(f"{type(e).__name__}: {e}") from e
    except OSError as e:
        # connection reset / refused while talking to the server
        raise LlmUnavailable(str(e)) from e
    try:
        data = json.loads(raw.decode("utf-8"))
        content = data["message"]["content"]
        if not isinstance(content, str):
            raise TypeError(f"content is {type(content).__name__}")
    except (UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError) as e:
        raise LlmBadResponse(f"malformed response: {type(e).__name__}: {e}") from e
    if data.get("done_reason") == "length":
        raise LlmBadResponse("answer cut at num_predict (model kept generating)")
    return THINK_RE.sub("", content).strip()
