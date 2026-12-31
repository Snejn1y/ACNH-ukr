"""Will the text fit its window: line widths in the game font, not in characters.

The dialogue font (Rodin NTLG EB, romfs/Font/ScalableFont) is measured once; `fit init` stores
its glyph advances and, per archive, the window the original text was written for: in the
dialogue archives (BOXED) the Russian lines stop at one width and one number of lines per page
(p99: ~19 900 font units, 3 lines). Elsewhere (item names, UI) every string has its own box, so
the string's own EN/RU lines are the limit, as before but measured in the font.
"""
import json
import re
import struct
from pathlib import Path

from .checks import PAGE_BREAK, visible_text
from .db import StateDB
from .tags import Tag, split_markup

FIT_FILE = "state/fit.json"
FONT = "nintendoP_RodinNTLG-EB_003_Park.bfotf"
BOXED = ("Dialog", "Mail", "TalkFtr", "TalkNNpc", "TalkObj", "TalkSNpc", "TalkSys", "Tutorials")
_KEY = 0x49621806            # the Switch's XOR key of bfttf/bfotf font files
CAP_QUANTILE = 0.99
# The speech balloon: the game wraps an over-long line itself, word by word, and turns the page
# after 3 lines. The official Russian text relies on it where a name of unknown width is inserted.
BALLOON = ("TalkFtr", "TalkNNpc", "TalkObj", "TalkSNpc", "TalkSys", "Tutorials")
BALLOON_LINES = 3
# Letters are set in another font and the game cuts an over-long line in the middle of a word: a
# line of 19 006 units of that font broke, 99 % of the EN lines are under 18 911.
LETTER_FONT = "nintendoP_Seurat-B.bfttf"
LETTER_WIDTH = 18950

# Room for what the game inserts, in font units ("…" is measured). A name: 10 letters, as wide as
# the room the Russian lines leave for {110.5} and {110.6}; items as in the English lines.
NAME, ITEM, NUMBER, RANK = 7000, 11000, 3500, 2000
_NAMES_110 = {1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 15, 17, 31, 33, 34}


def reserve(tag: Tag) -> int:
    """Width kept free for an insertion tag; 0 for tags that print nothing."""
    g, t = tag.group, tag.type
    if tag.closing:
        return 0
    if g == 110:
        return NAME if t in _NAMES_110 else 5500 if t == 7 else 0
    if g == 115 or (g, t) == (150, 6):
        return NAME
    if g == 125 or g == 135 or (g, t) in ((150, 0), (150, 3)):
        return ITEM
    if (g, t) == (140, 4):          # the Happy Home Academy's rank: "А+"
        return RANK
    if g == 140:
        return ITEM
    if g == 90:
        return NAME if t in (21, 22, 23, 24, 26, 44) else NUMBER
    if (g, t) == (50, 21):          # " миль" after a number
        return NUMBER
    return 0


def inserts_text(markup: str) -> bool:
    return any(isinstance(p, Tag) and reserve(p) for p in split_markup(markup))


def font_bytes(romfs, name=FONT) -> bytes:
    """The dialogue font as a plain OpenType file, out of romfs/Font/ScalableFont.sarc.zs."""
    import zstandard
    from .formats.sarc import read_sarc
    data = zstandard.ZstdDecompressor().decompress(
        (Path(romfs) / "Font" / "ScalableFont.sarc.zs").read_bytes(), max_output_size=1 << 28)
    raw = dict(read_sarc(data).files)[name]
    n = (len(raw) - 8) // 4
    words = struct.unpack(f">{n}I", raw[8:8 + 4 * n])
    return struct.pack(f">{n}I", *(w ^ _KEY for w in words))


def glyph_widths(font: bytes) -> dict:
    import io
    from fontTools.ttLib import TTFont
    t = TTFont(io.BytesIO(font))
    hm = t["hmtx"].metrics
    return {chr(cp): hm[g][0] for cp, g in t.getBestCmap().items() if cp < 0x10000}


class Fit:
    def __init__(self, widths: dict, caps: dict, letter=None):
        self.widths, self.caps = widths, caps
        self.letter = letter            # Fit of the letters' font
        self._width = {}
        self._default = max(widths.values()) if widths else 1000    # unknown glyph: count wide

    def measure(self, text: str) -> int:
        w = self.widths
        return sum(w.get(c, self._default) for c in text)

    def face(self, archive: str) -> "Fit":
        """The measurements of the font this archive is shown in."""
        return self.letter if archive == "Mail" and self.letter else self

    def width(self, markup: str) -> int:
        """Width of a line of markup with room for the inserted names, numbers and "…"."""
        if markup in self._width:
            return self._width[markup]
        tags = [p for p in split_markup(markup) if isinstance(p, Tag) and not p.closing]
        dots = sum((t.group, t.type) == (110, 0) for t in tags)
        w = (self.measure(visible_text(markup)) + sum(map(reserve, tags))
             + (dots * self.measure("…") if dots else 0))
        self._width[markup] = w
        return w

    def _row(self, texts) -> tuple:
        width, lines = 1, 1
        for text in texts:
            for page in text.split(PAGE_BREAK):
                ls = visible_text(page).split("\n")
                lines = max(lines, len(ls))
                width = max(width, *(self.measure(l) for l in ls))
        return width, lines

    def limits(self, archive: str, en: str, ru: str) -> tuple:
        """(max line width, max lines per page) for the Ukrainian text of this string."""
        if archive in self.caps:
            # the window's width, or EN's if wider; a single over-long RU line (the RU text has
            # some, up to twice the window) must not widen the window for the Ukrainian text
            cap_w, cap_lines = self.caps[archive]
            # (not in the balloon: it breaks a line of 20 099 units, whatever the EN line was)
            row_w = 0 if archive in BALLOON else self._row((en,))[0]
            return max(cap_w, row_w), max(cap_lines, self._row((ru,))[1])
        return self._row((en, ru))


def _quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else 0


def build_fit(romfs, db_path, path=FIT_FILE) -> Fit:
    """Measure the font and the original windows; saves `path`."""
    widths = glyph_widths(font_bytes(romfs))
    fit = Fit(widths, {})
    db = StateDB(db_path)
    try:
        caps = {}
        for archive in BOXED:
            ws, ls = [], []
            for (ru,) in db._con.execute("SELECT ru FROM lines WHERE archive=?", (archive,)):
                for page in ru.split(PAGE_BREAK):
                    lines = visible_text(page).split("\n")
                    ls.append(len(lines))
                    ws += [fit.measure(l) for l in lines]
            if ws:
                caps[archive] = [_quantile(ws, CAP_QUANTILE), _quantile(ls, CAP_QUANTILE)]
        # every Talk* archive speaks in the same balloon; one with shorter texts (TalkFtr) would
        # otherwise get a narrower window than the balloon has
        talk = max((w for a, (w, _) in caps.items() if a.startswith("Talk")), default=0)
        for a in caps:
            if a.startswith("Talk"):
                caps[a][0] = talk
    finally:
        db.close()
    fit.caps = caps
    letter = glyph_widths(font_bytes(romfs, LETTER_FONT))
    fit.letter = Fit(letter, {"Mail": (LETTER_WIDTH, caps["Mail"][1])}) if "Mail" in caps else None
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({"widths": widths, "caps": caps, "letter": letter}, ensure_ascii=False),
                          encoding="utf-8")
    return fit


SELECT_LISTS = ("STR_Select",)
LAID_OUT = ("Bbs/",)        # bulletin-board notices: "★ title ★" line, then hand-wrapped text
VARIANT_LABEL = re.compile(r"_[a-z]$")


def is_phrase_list(archive: str, file: str, label: str) -> bool:
    """Strings whose lines are separate phrases (alternatives / choices), not wrapped text:
    STR_Select_* menus and the villagers' *_a / *_b labels; also laid-out notices (Bbs/*) whose
    first line is a title."""
    return (file.rsplit("/", 1)[-1].startswith(SELECT_LISTS) or file.startswith(LAID_OUT)
            or (archive.startswith("Talk") and bool(VARIANT_LABEL.search(label or ""))))


def apply_fit(db_path, fit, dry_run=False, since=None) -> dict:
    """Re-wrap the done Ukrainian lines in font units and set their too_long flag again; no
    model involved. `since`: only lines updated at or after that time (e.g. after edits).
    Returns {"rewrapped": n, "too_long": n, "done": n}."""
    from .build_mod import translation_valid
    from .checks import TOO_LONG, overflows
    from .wrap import is_multiline, page_lines, rewrap, split_pages
    out = {"rewrapped": 0, "too_long": 0, "done": 0}
    db = StateDB(db_path)
    try:
        rows = db._con.execute(
            "SELECT id, archive, file, label, en, ru, uk, flags FROM lines WHERE status='done'"
            + (" AND updated>=?" if since else ""), (since,) if since else ()).fetchall()
        changes = []
        for id_, archive, file, label, en, ru, uk, flags in rows:
            out["done"] += 1
            font = fit.face(archive)
            limits = font.limits(archive, en, ru)
            keep = is_phrase_list(archive, file, label)   # one phrase per line, not wrapping
            new = uk
            if is_multiline(en, ru) and not keep:
                if archive in BALLOON:
                    new = rewrap(uk, limits[0], fit.measure, fit.width, inserts_text)
                    split = split_pages(new, fit.caps[archive][0], BALLOON_LINES, fit.width)
                    if split != new and translation_valid(ru, split, en):
                        new = rewrap(split, limits[0], fit.measure, fit.width, inserts_text)
                else:
                    new = rewrap(uk, limits[0], font.measure, font.width)
                    if any(p.strip("\n").count("\n") >= limits[1] for p in new.split(PAGE_BREAK)):
                        new = rewrap(uk, limits[0], font.measure)   # no line to spare for names
            old_flags = json.loads(flags or "[]")
            new_flags = [f for f in old_flags if f != TOO_LONG]
            if (any(page_lines(p, limits[0], fit.width) > limits[1] for p in new.split(PAGE_BREAK))
                    if archive in BALLOON else overflows(new, limits, font.measure)):
                new_flags.append(TOO_LONG)
                out["too_long"] += 1
            out["rewrapped"] += new != uk
            if (new, new_flags) != (uk, old_flags):
                changes.append((new, json.dumps(new_flags, ensure_ascii=False), id_))
        if not dry_run and changes:
            with db._con:
                db._con.executemany("UPDATE lines SET uk=?, flags=? WHERE id=?", changes)
    finally:
        db.close()
    return out


def load_fit(path=FIT_FILE):
    """The saved measurements, or None (then lengths are counted in characters)."""
    p = Path(path)
    if not p.is_file():
        return None
    d = json.loads(p.read_text(encoding="utf-8"))
    caps = {k: tuple(v) for k, v in d["caps"].items()}
    letter = d.get("letter")
    return Fit(d["widths"], caps, letter and Fit(letter, {"Mail": (LETTER_WIDTH, caps["Mail"][1])}))
