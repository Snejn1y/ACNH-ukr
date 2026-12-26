"""Greedy re-wrapping of Ukrainian markup within each {0.4}-delimited page."""
import re

from .checks import PAGE_BREAK, visible_text

# a line break right after a pause tag ({10.0:...}) is deliberate, like EN's
# "I caught a squid!{pause}\nIt's off the hook!": the second sentence starts a new line
PAUSE_BREAK = re.compile(r"(\{10\.0:[0-9a-f]*\})\n")
# a page that opens with a coloured heading on a line of its own ("Подія: {0.3:0100}Обон{0.3:ffff}\n
# Відзначається…"): the text after the heading starts a new sentence on a new line
HEADING_BREAK = re.compile(
    r"(\n*(?:Подія: )?\{0\.3:(?!ffff)[0-9a-f]+\}(?:(?!\{0\.3:)[^\n])+\{0\.3:ffff\})\n"
    r"(?=(?:\{[^{}]*\})*[«\"0-9A-ZА-ЯҐЄІЇ])")

# a break next to a text-size tag ({0.2:4b00} small print under a line, museum plaques) when a new
# sentence starts after it
SIZE_BREAK = re.compile(
    r"(\{0\.2:[^{}]*\}(?:\{[^{}]*\})*\n(?=(?:\{[^{}]*\})*[«\"(0-9A-ZА-ЯҐЄІЇ])"
    r"|\n(?=(?:\{[^{}]*\})*\{0\.2:[^{}]*\}(?:\{[^{}]*\})*[«\"(0-9A-ZА-ЯҐЄІЇ]))")


def _wrap_page(page: str, max_len, measure=len) -> str:
    stripped = page.rstrip("\n")
    tail = page[len(stripped):]
    body = stripped.lstrip("\n")
    head = stripped[:len(stripped) - len(body)]
    lines, cur, cur_len, space = [], [], 0, measure(" ")
    for w in body.replace("\n", " ").split(" "):
        wl = measure(visible_text(w))
        if cur and cur_len + space + wl > max_len:
            lines.append(" ".join(cur))
            cur, cur_len = [w], wl
        else:
            cur_len += wl + (space if cur else 0)
            cur.append(w)
    lines.append(" ".join(cur))
    return head + "\n".join(lines) + tail


def is_multiline(en: str, ru: str) -> bool:
    """True if EN or RU (visible text) has a line break; single-line sources stay single-line."""
    return "\n" in visible_text(en) or "\n" in visible_text(ru)


def rewrap(uk_markup: str, max_len, measure=len) -> str:
    """Greedy re-wrap to `max_len` (in `measure` units: characters, or font units, see fit.py);
    max_len None joins each page into one line (no breaks)."""
    if max_len is None:
        max_len = float("inf")
    def page(p):
        m = SIZE_BREAK.search(p)
        if m and visible_text(p[:m.start()]).strip():
            return page(p[:m.start()] + m[1][:-1]) + "\n" + page(p[m.end():])
        m = HEADING_BREAK.match(p)
        if m:
            return _wrap_page(m[1], max_len, measure) + "\n" + page(p[m.end():])
        parts = PAUSE_BREAK.split(p)        # text, tag, text, tag, text ...
        out = _wrap_page(parts[0], max_len, measure)
        for k in range(1, len(parts), 2):
            out += parts[k] + "\n" + _wrap_page(parts[k + 1], max_len, measure)
        return out
    return PAGE_BREAK.join(page(p) for p in uk_markup.split(PAGE_BREAK))
