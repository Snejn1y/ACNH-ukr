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

FIT_FILE = "state/fit.json"
FONT = "nintendoP_RodinNTLG-EB_003_Park.bfotf"
BOXED = ("Dialog", "Mail", "TalkFtr", "TalkNNpc", "TalkObj", "TalkSNpc", "TalkSys", "Tutorials")
_KEY = 0x49621806            # the Switch's XOR key of bfttf/bfotf font files
CAP_QUANTILE = 0.99


def font_bytes(romfs) -> bytes:
    """The dialogue font as a plain OpenType file, out of romfs/Font/ScalableFont.sarc.zs."""
    import zstandard
    from .formats.sarc import read_sarc
    data = zstandard.ZstdDecompressor().decompress(
        (Path(romfs) / "Font" / "ScalableFont.sarc.zs").read_bytes(), max_output_size=1 << 28)
    raw = dict(read_sarc(data).files)[FONT]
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
    def __init__(self, widths: dict, caps: dict):
        self.widths, self.caps = widths, caps
        self._default = max(widths.values()) if widths else 1000    # unknown glyph: count wide

    def measure(self, text: str) -> int:
        w = self.widths
        return sum(w.get(c, self._default) for c in text)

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
            row_w = self._row((en,))[0]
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
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({"widths": widths, "caps": caps}, ensure_ascii=False),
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
    from .checks import TOO_LONG, overflows
    from .wrap import is_multiline, rewrap
    out = {"rewrapped": 0, "too_long": 0, "done": 0}
    db = StateDB(db_path)
    try:
        rows = db._con.execute(
            "SELECT id, archive, file, label, en, ru, uk, flags FROM lines WHERE status='done'"
            + (" AND updated>=?" if since else ""), (since,) if since else ()).fetchall()
        changes = []
        for id_, archive, file, label, en, ru, uk, flags in rows:
            out["done"] += 1
            limits = fit.limits(archive, en, ru)
            keep = is_phrase_list(archive, file, label)   # one phrase per line, not wrapping
            new = rewrap(uk, limits[0], fit.measure) if is_multiline(en, ru) and not keep else uk
            old_flags = json.loads(flags or "[]")
            new_flags = [f for f in old_flags if f != TOO_LONG]
            if overflows(new, limits, fit.measure):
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
    return Fit(d["widths"], {k: tuple(v) for k, v in d["caps"].items()})
