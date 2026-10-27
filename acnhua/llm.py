"""Minimal OpenAI-compatible chat client (Ollama)."""
import json
import re
import urllib.request

THINK_RE = re.compile(r"<think>.*?</think>", re.S)


class LlmUnavailable(Exception):
    pass


def chat(url: str, model: str, system: str, user: str, temperature: float, timeout: float) -> str:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "reasoning_effort": "none",
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(f"{url}/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        # URLError, timeouts, connection resets are OSError subclasses
        raise LlmUnavailable(str(e)) from e
    return THINK_RE.sub("", content or "").strip()
