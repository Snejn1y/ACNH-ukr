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

# lines of their own in the letters of the Happy Home Academy: the score ("Бали: {90.8}. Ранг:
# {140.4}.") and the "☆ title ☆" under it
ROW_BREAK = re.compile(r"([^\n{]*\{90\.8:[^{}]*\}[^\n{]*\{140\.4:[^{}]*\}\.|☆[^☆\n]+☆)\n")
# two or more lines in a row with nothing but an insertion: a list (the goods on the shop's sign) or
# a name said over and over
_INSERTION = (r"(?:\{(?:0|10|20|40|50)\.[^{}]*\})*\{(?:90|110|115|125|135|140)\.(?!0\})[^{}]*\}"
              r"(?:\{[^{}]*\})*")
LIST_BREAK = re.compile(rf"(?:^|\n)({_INSERTION}(?:\n{_INSERTION})+)(?=\n|$)")


def _wrap_page(page: str, max_len, measure=len, width=None, unknown=None) -> str:
    width = width or (lambda markup: measure(visible_text(markup)))
    stripped = page.rstrip("\n")
    tail = page[len(stripped):]
    body = stripped.lstrip("\n")
    head = stripped[:len(stripped) - len(body)]
    lines, cur, cur_len, space = [], [], 0, width(" ")
    for w in body.replace("\n", " ").split(" "):
        wl = width(w)
        if cur and cur_len + space + wl > max_len:
            lines.append(" ".join(cur))
            cur, cur_len = [w], wl
        else:
            cur_len += wl + (space if cur else 0)
            cur.append(w)
    lines.append(" ".join(cur))
    if unknown:     # from the first line with an insertion on, the game does the wrapping; an
        # insertion that opens a line may be short enough for the line before
        k = next((i for i, l in enumerate(lines) if unknown(l)), len(lines))
        if 0 < k < len(lines) and unknown(lines[k].split(" ")[0]):
            k -= 1
        lines[k:] = [" ".join(lines[k:])] if lines[k:] else []
    return head + "\n".join(lines) + tail


def is_multiline(en: str, ru: str) -> bool:
    """True if EN or RU (visible text) has a line break; single-line sources stay single-line."""
    return "\n" in visible_text(en) or "\n" in visible_text(ru)


def rewrap(uk_markup: str, max_len, measure=len, width=None, unknown=None) -> str:
    """Greedy re-wrap to `max_len` (in `measure` units: characters, or font units, see fit.py);
    max_len None joins each page into one line (no breaks). `width`: width of a word of markup, with
    room for insertions (Fit.width). `unknown`: says if a line has an insertion of unknown width;
    from that line on the text is left unbroken for the game to wrap (speech balloons only)."""
    if max_len is None:
        max_len = float("inf")
    def page(p):
        m = ROW_BREAK.match(p)
        if m:
            return _wrap_page(m[1], max_len, measure, width, unknown) + "\n" + page(p[m.end():])
        m = LIST_BREAK.search(p)
        if m:
            before, after = p[:m.start()], p[m.end():]
            return ((page(before) + "\n" if before else "") + m[1]
                    + ("\n" + page(after[1:]) if after else ""))
        m = SIZE_BREAK.search(p)
        if m and visible_text(p[:m.start()]).strip():
            return page(p[:m.start()] + m[1][:-1]) + "\n" + page(p[m.end():])
        m = HEADING_BREAK.match(p)
        if m:
            return _wrap_page(m[1], max_len, measure, width, unknown) + "\n" + page(p[m.end():])
        parts = PAUSE_BREAK.split(p)        # text, tag, text, tag, text ...
        out = _wrap_page(parts[0], max_len, measure, width, unknown)
        for k in range(1, len(parts), 2):
            out += parts[k] + "\n" + _wrap_page(parts[k + 1], max_len, measure, width, unknown)
        return out
    return PAGE_BREAK.join(page(p) for p in uk_markup.split(PAGE_BREAK))


# the end of a sentence with the pauses that belong to it; the next one opens with a capital or tag
SENTENCE_END = re.compile(
    r"(?:[.!?…♪]|\{110\.0\})[»)]?(?:\{/[^{}]*\}|\{0\.3:ffff\}|\{(?:10|20|40)\.[^{}]*\})*(?P<gap>[ \n]+)"
    r"(?=(?:\{[^{}]*\})*(?:[«\"(—A-ZА-ЯҐЄІЇ]|\d))")


def page_lines(page: str, max_len, width) -> int:
    """Lines the page takes on screen when over-long lines are wrapped by the game."""
    return sum(_wrap_page(l, max_len, width=width).count("\n") + 1 for l in page.strip("\n").split("\n"))


def split_pages(uk_markup: str, max_len, max_lines: int, width) -> str:
    """A page longer than `max_lines` gets a page break between two sentences, so that the game
    does not turn the page in the middle of one; left alone if no break point helps."""
    def split(page):
        n = page_lines(page, max_len, width)
        if n <= max_lines:
            return [page]
        best = None
        for m in SENTENCE_END.finditer(page):
            a, b = page[:m.start("gap")], page[m.end():]
            opened = [t for t in re.findall(r"\{0\.[23]:[^{}]*\}", a)]
            if any(t not in ("{0.3:ffff}", "{0.2:6400}") for t in
                   {t[:5]: t for t in opened}.values()):
                continue                    # inside a coloured or small-print passage
            b = rewrap(b, max_len, width=width) if "\n" in b else b
            la, lb = page_lines(a, max_len, width), page_lines(b, max_len, width)
            if la <= max_lines and lb < n and (best is None or (max(la, lb), abs(la - lb)) < best[0]):
                best = (max(la, lb), abs(la - lb)), a, b
        return [best[1], *split(best[2])] if best else [page]
    return PAGE_BREAK.join(q for p in uk_markup.split(PAGE_BREAK) for q in split(p))
