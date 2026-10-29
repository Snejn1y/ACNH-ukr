"""Greedy re-wrapping of Ukrainian markup within each {0.4}-delimited page."""
from .checks import PAGE_BREAK, visible_text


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
    return PAGE_BREAK.join(_wrap_page(p, max_len, measure) for p in uk_markup.split(PAGE_BREAK))
