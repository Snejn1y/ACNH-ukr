"""Greedy re-wrapping of Ukrainian markup within each {0.4}-delimited page."""
from .checks import PAGE_BREAK, visible_text


def _wrap_page(page: str, max_len: int) -> str:
    stripped = page.rstrip("\n")
    tail = page[len(stripped):]
    body = stripped.lstrip("\n")
    head = stripped[:len(stripped) - len(body)]
    lines, cur, cur_len = [], [], 0
    for w in body.replace("\n", " ").split(" "):
        wl = len(visible_text(w))
        if cur and cur_len + 1 + wl > max_len:
            lines.append(" ".join(cur))
            cur, cur_len = [w], wl
        else:
            cur_len += wl + (1 if cur else 0)
            cur.append(w)
    lines.append(" ".join(cur))
    return head + "\n".join(lines) + tail


def rewrap(uk_markup: str, max_len: int) -> str:
    return PAGE_BREAK.join(_wrap_page(p, max_len) for p in uk_markup.split(PAGE_BREAK))
